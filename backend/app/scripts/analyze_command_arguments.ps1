$tokens = $null
$errors = $null
$source = [Console]::In.ReadToEnd()
$ast = [System.Management.Automation.Language.Parser]::ParseInput($source, [ref]$tokens, [ref]$errors)

if ($errors.Count -gt 0) {
    @{
        errors = @($errors | ForEach-Object { $_.Message })
        commands = @()
    } | ConvertTo-Json -Depth 8 -Compress
    exit 0
}

function Get-ArgumentInfo($name, $value, $line) {
    $kind = 'unknown'
    if ($value -is [System.Management.Automation.Language.VariableExpressionAst] -and
        $value.VariablePath.UserPath -in @('true', 'false')) {
        $kind = 'boolean'
    } elseif ($value -is [System.Management.Automation.Language.ArrayLiteralAst] -or
        $value -is [System.Management.Automation.Language.ArrayExpressionAst]) {
        $kind = 'collection'
    } elseif ($name -eq 'ResourceDelegates' -and (Test-DelegateOperation $value @('Isplit', 'Csplit'))) {
        $kind = 'split_delegate_property'
    }
    @{ name = $name; kind = $kind; line = $line }
}

function Test-DelegateOperation($value, $operators) {
    return ($value -is [System.Management.Automation.Language.BinaryExpressionAst] -and
        $value.Operator.ToString() -in $operators -and
        $value.Left -is [System.Management.Automation.Language.MemberExpressionAst] -and
        $value.Left.Member.Value -eq 'ResourceDelegates' -and
        $value.Right -is [System.Management.Automation.Language.StringConstantExpressionAst] -and
        $value.Right.Value.Trim() -eq ',')
}

$variables = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.VariableExpressionAst] }, $true)

function Test-TableWrite($reference) {
    $target = $reference
    while ($target.Parent -is [System.Management.Automation.Language.MemberExpressionAst] -or
        $target.Parent -is [System.Management.Automation.Language.IndexExpressionAst]) {
        $target = $target.Parent
    }
    $assignment = $target.Parent
    return ($assignment -is [System.Management.Automation.Language.AssignmentStatementAst] -and
        $assignment.Left -eq $target)
}

function Get-LiteralSplat($splat) {
    # Resolve only a dominating literal assignment in the same script block. An intervening
    # read/write may alias or mutate the table; do not infer keys in that case.
    $parents = for ($p = $splat.Parent; $p; $p = $p.Parent) {
        $p
        if ($p -is [System.Management.Automation.Language.ScriptBlockAst]) { break }
    }
    $loops = @($parents | Where-Object { $_ -is [System.Management.Automation.Language.LoopStatementAst] })
    foreach ($loop in $loops) {
        $loopReferences = @($variables | Where-Object {
            $_.VariablePath.UserPath -eq $splat.VariablePath.UserPath -and
            $_.Extent.StartOffset -gt $loop.Extent.StartOffset -and
            $_.Extent.EndOffset -le $loop.Extent.EndOffset
        })
        if ($loopReferences | Where-Object { Test-TableWrite $_ }) { return }
    }
    $references = @($variables | Where-Object {
        $_.VariablePath.UserPath -eq $splat.VariablePath.UserPath -and
        $_.Extent.StartOffset -lt $splat.Extent.StartOffset -and -not $_.Splatted
    })
    if (-not $references.Count) { return }
    $last = $references[-1]
    $assignment = $last.Parent
    if ($assignment -is [System.Management.Automation.Language.AssignmentStatementAst] -and
        $assignment.Left -eq $last -and $assignment.Operator -eq 'Equals' -and
        $assignment.Parent -in $parents -and
        $assignment.Right.Expression -is [System.Management.Automation.Language.HashtableAst]) {
        $assignment.Right.Expression
    }
}

$commands = @(
    $ast.FindAll({ param($node) $node -is [System.Management.Automation.Language.CommandAst] }, $true) |
        ForEach-Object {
            $command = $_
            $name = $command.GetCommandName()
            if (-not $name) { return }
            $parameters = @(
                for ($i = 1; $i -lt $command.CommandElements.Count; $i++) {
                    $element = $command.CommandElements[$i]
                    if ($element -is [System.Management.Automation.Language.VariableExpressionAst] -and $element.Splatted) {
                        $table = Get-LiteralSplat $element
                        if (-not $table) {
                            Get-ArgumentInfo $null $null $element.Extent.StartLineNumber
                        } else {
                            foreach ($pair in $table.KeyValuePairs) {
                                $value = $pair.Item2.PipelineElements | Select-Object -First 1
                                $expr = $value.Expression
                                if ($pair.Item2.PipelineElements.Count -gt 1 -and -not (
                                    $pair.Item2.PipelineElements.Count -eq 2 -and
                                    (Test-DelegateOperation $expr @('Isplit', 'Csplit')) -and
                                    $pair.Item2.PipelineElements[1].Extent.Text -match '^ForEach-Object\s+\{\s*\$_\.Trim\(\)\s*\}$'
                                )) { $expr = $null }
                                Get-ArgumentInfo $pair.Item1.Value $expr $pair.Item1.Extent.StartLineNumber
                            }
                        }
                        continue
                    }
                    if ($element -isnot [System.Management.Automation.Language.CommandParameterAst]) { continue }
                    $argument = $element.Argument
                    if (-not $argument -and $i + 1 -lt $command.CommandElements.Count) {
                        $next = $command.CommandElements[$i + 1]
                        if ($next -isnot [System.Management.Automation.Language.CommandParameterAst]) {
                            $argument = $next
                        }
                    }
                    if ($argument -is [System.Management.Automation.Language.ParenExpressionAst] -and
                        $argument.Pipeline.PipelineElements.Count -eq 1) {
                        $argument = $argument.Pipeline.PipelineElements[0].Expression
                    }
                    Get-ArgumentInfo $element.ParameterName $argument $element.Extent.StartLineNumber
                }
            )
            @{ name = $name; parameters = $parameters }
        }
)

$joined = @($ast.FindAll({ param($n)
    if ($n -isnot [System.Management.Automation.Language.HashtableAst]) { return $false }
    foreach ($pair in $n.KeyValuePairs) {
        if ($pair.Item1.Value -eq 'ResourceDelegates' -and $pair.Item2.PipelineElements.Count -eq 1 -and
            (Test-DelegateOperation $pair.Item2.PipelineElements[0].Expression @('Join'))) { return $true }
    }
    return $false
}, $true) | ForEach-Object { $_.Extent.StartLineNumber })

$inputs = @(foreach ($var in $variables) {
    $member = $var.Parent
    if ($member -isnot [System.Management.Automation.Language.MemberExpressionAst] -or
        $member.Member.Value -ne 'Text' -or -not $var.VariablePath.IsUnqualified -or
        $var.VariablePath.UserPath -notmatch 'Delegate') { continue }
    for ($p = $member.Parent; $p; $p = $p.Parent) {
        if ($p -is [System.Management.Automation.Language.AssignmentStatementAst]) {
            if ($p.Left.Member.Value -eq 'ResourceDelegates') {
                $refs = @($variables | Where-Object {
                    $_.VariablePath.UserPath -eq $var.VariablePath.UserPath -and $_.Parent.Member.Value -ne 'Text'
                })
                $inputInfo = @{ variable = $var.VariablePath.UserPath; line = $var.Extent.StartLineNumber }
                if (-not $refs.Count) {
                    $inputInfo
                } elseif ($refs.Count -eq 1) {
                    $assignment = $refs[0].Parent
                    $lookup = $assignment.Right.Expression
                    if ($assignment.Left -eq $refs[0] -and
                        $lookup -is [System.Management.Automation.Language.InvokeMemberExpressionAst] -and
                        $lookup.Member.Value -eq 'FindName' -and $lookup.Arguments.Count -eq 1 -and
                        $lookup.Arguments[0] -is [System.Management.Automation.Language.StringConstantExpressionAst]) {
                        $inputInfo.control = $lookup.Arguments[0].Value
                        $inputInfo
                    }
                }
            }
            break
        }
        if ($p -is [System.Management.Automation.Language.ScriptBlockAst]) { break }
    }
})
$xaml = @($ast.FindAll({ param($n)
    $n -is [System.Management.Automation.Language.StringConstantExpressionAst] -and
    $n.Value.TrimStart().StartsWith('<Window')
}, $true) | ForEach-Object { $_.Value })

@{ errors = @(); commands = $commands; delegateJoins = $joined; delegateInputs = $inputs; xaml = $xaml } |
    ConvertTo-Json -Depth 8 -Compress
