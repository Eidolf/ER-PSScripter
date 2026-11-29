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

$commands = @(
    $ast.FindAll({ param($node) $node -is [System.Management.Automation.Language.CommandAst] }, $true) |
        ForEach-Object {
            $command = $_
            $name = $command.GetCommandName()
            if (-not $name) { return }
            $parameters = @(
                for ($i = 1; $i -lt $command.CommandElements.Count; $i++) {
                    $element = $command.CommandElements[$i]
                    if ($element -isnot [System.Management.Automation.Language.CommandParameterAst]) { continue }
                    $argument = $element.Argument
                    if (-not $argument -and $i + 1 -lt $command.CommandElements.Count) {
                        $next = $command.CommandElements[$i + 1]
                        if ($next -isnot [System.Management.Automation.Language.CommandParameterAst]) {
                            $argument = $next
                        }
                    }
                    $kind = 'unknown'
                    if ($argument -is [System.Management.Automation.Language.VariableExpressionAst] -and
                        $argument.VariablePath.UserPath -in @('true', 'false')) {
                        $kind = 'boolean'
                    } elseif ($argument -is [System.Management.Automation.Language.ArrayLiteralAst] -or
                        $argument -is [System.Management.Automation.Language.ArrayExpressionAst]) {
                        $kind = 'collection'
                    }
                    @{
                        name = $element.ParameterName
                        kind = $kind
                        line = $element.Extent.StartLineNumber
                    }
                }
            )
            @{ name = $name; parameters = $parameters }
        }
)

@{ errors = @(); commands = $commands } | ConvertTo-Json -Depth 8 -Compress
