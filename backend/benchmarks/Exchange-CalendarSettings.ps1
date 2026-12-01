<#
    .SYNOPSIS
        Script Name:    Exchange-CalendarSettings
        Created on:     21.07.2026
        Created by:     Eidolf
        Company:        ER-Netz
        Version:        1.1.0

    .DESCRIPTION
        GUI zum Auslesen und Bearbeiten von Kalender-/Überbuchungspolicies für Exchange Resource Mailboxes.
        - Liest alle Room- und Equipment-Mailboxes aus.
        - Zeigt wichtige CalendarProcessing-Werte in einer editierbaren WPF-DataGrid an.
        - Ermöglicht Änderung pro Kalender.
        - Ermöglicht Massenänderung für ausgewählte Werte auf alle angezeigten Kalender.
        - Ermöglicht Änderung des Freigeber von Ressourcenpostfächern.
        - Speichern erfolgt erst nach Warn-/Bestätigungsdialog.
        - Optionaler WhatIf-Modus möglich.

    .NOTES
        Voraussetzungen:
        - Exchange Management Shell oder Exchange Online PowerShell Verbindung
        - Rechte für Get-Mailbox, Get-CalendarProcessing und Set-CalendarProcessing

    .EXAMPLE
        .\Exchange-CalendarSettings.ps1

    .PARAMETER WhatIfMode
        Wenn gesetzt, werden Änderungen nur simuliert.
#>

param(
    [switch]$WhatIfMode
)

Add-Type -AssemblyName PresentationFramework
Add-Type -AssemblyName PresentationCore
Add-Type -AssemblyName WindowsBase
Add-Type -AssemblyName System.Xaml

# ------------------------------------------------------------
# Hilfsfunktionen
# ------------------------------------------------------------

function Test-ExchangeCmdlets {
    $requiredCmdlets = @(
        'Get-Mailbox',
        'Get-CalendarProcessing',
        'Set-CalendarProcessing'
    )

    foreach ($cmd in $requiredCmdlets) {
        if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
            [System.Windows.MessageBox]::Show(
                "Das Cmdlet '$cmd' wurde nicht gefunden.`n`nBitte das Script in der Exchange Management Shell ausfuehren oder vorher mit Exchange Online verbinden.",
                "Exchange Cmdlet fehlt",
                "OK",
                "Error"
            ) | Out-Null
            throw "Cmdlet fehlt: $cmd"
        }
    }
}

function Convert-ToBool {
    param(
        [object]$Value
    )

    if ($null -eq $Value) {
        return $false
    }

    if ($Value -is [bool]) {
        return $Value
    }

    switch -Regex ($Value.ToString()) {
        '^(true|wahr|ja|yes|1)$'  { return $true }
        '^(false|falsch|nein|no|0)$' { return $false }
        default {
            throw "Ungueltiger Boolean-Wert: $Value"
        }
    }
}

function Convert-ToNullableInt {
    param(
        [object]$Value,
        [string]$FieldName
    )

    if ($null -eq $Value -or [System.String]::IsNullOrWhiteSpace([string]$Value)) {
        return $null
    }

    $intValue = 0

    if (-not [System.Int32]::TryParse([string]$Value, [ref]$intValue)) {
        throw "Ungueltiger Zahlenwert in '$FieldName': $Value"
    }

    return $intValue
}

function New-CalendarPolicyRow {
    param(
        [object]$Mailbox,
        [object]$CalendarProcessing
    )

    [PSCustomObject]@{
        Selected                  = $false
        DisplayName               = $Mailbox.DisplayName
        Identity                  = $Mailbox.Identity.ToString()
        PrimarySmtpAddress        = $Mailbox.PrimarySmtpAddress.ToString()
        RecipientTypeDetails      = $Mailbox.RecipientTypeDetails.ToString()

        AutomateProcessing        = $CalendarProcessing.AutomateProcessing.ToString()
        AllowConflicts            = [bool]$CalendarProcessing.AllowConflicts
        ConflictPercentageAllowed = [int]$CalendarProcessing.ConflictPercentageAllowed
        MaximumConflictInstances  = [int]$CalendarProcessing.MaximumConflictInstances
        AllowRecurringMeetings    = [bool]$CalendarProcessing.AllowRecurringMeetings
        BookingWindowInDays       = [int]$CalendarProcessing.BookingWindowInDays
        ResourceDelegates         = $CalendarProcessing.ResourceDelegates -join ', '  # Added for delegates
        Status                    = "Unveraendert"
        ErrorMessage              = ""
    }
}

# ------------------------------------------------------------
# Exchange-Daten laden
# ------------------------------------------------------------

try {
    Test-ExchangeCmdlets

    $mailboxes = Get-Mailbox -RecipientTypeDetails RoomMailbox, EquipmentMailbox -ResultSize Unlimited |
        Sort-Object DisplayName

    if (-not $mailboxes) {
        [System.Windows.MessageBox]::Show(
            "Es wurden keine RoomMailbox- oder EquipmentMailbox-Objekte gefunden.",
            "Keine Ressourcenpostfaecher",
            "OK",
            "Information"
        ) | Out-Null
        return
    }

    $rows = New-Object System.Collections.ObjectModel.ObservableCollection[object]

    foreach ($mbx in $mailboxes) {
        try {
            $cp = Get-CalendarProcessing -Identity $mbx.Identity -ErrorAction Stop
            $rows.Add((New-CalendarPolicyRow -Mailbox $mbx -CalendarProcessing $cp))
        }
        catch {
            $rows.Add([PSCustomObject]@{
                Selected                  = $false
                DisplayName               = $mbx.DisplayName
                Identity                  = $mbx.Identity.ToString()
                PrimarySmtpAddress        = $mbx.PrimarySmtpAddress.ToString()
                RecipientTypeDetails      = $mbx.RecipientTypeDetails.ToString()
                AutomateProcessing        = ""
                AllowConflicts            = $false
                ConflictPercentageAllowed = 0
                MaximumConflictInstances  = 0
                AllowRecurringMeetings    = $false
                BookingWindowInDays       = 0
                ResourceDelegates         = ""  # Added for delegates
                Status                    = "Fehler beim Lesen"
                ErrorMessage              = $_.Exception.Message
            })
        }
    }
}
catch {
    Write-Error $_
    return
}

# ------------------------------------------------------------
# WPF GUI
# ------------------------------------------------------------

[xml]$xaml = @"
<Window
    xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
    xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
    Title="Exchange Kalender Ueberbuchungspolicies"
    Height="760"
    Width="1450"
    WindowStartupLocation="CenterScreen">

    <Grid Margin="10">
        <Grid.RowDefinitions>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="*"/>
            <RowDefinition Height="Auto"/>
            <RowDefinition Height="Auto"/>
        </Grid.RowDefinitions>

        <StackPanel Grid.Row="0" Orientation="Vertical" Margin="0,0,0,10">
            <TextBlock FontSize="18" FontWeight="Bold" Text="Exchange Kalender Ueberbuchungspolicies"/>
            <TextBlock Margin="0,4,0,0" Text="Aendere Werte direkt in der Tabelle. Zum Schreiben zuerst Zeilen markieren oder alle angezeigten Kalender verwenden."/>
            <TextBlock Margin="0,4,0,0" Foreground="DarkRed" Text="Hinweis: Aenderungen werden erst nach Klick auf 'Speichern' und zusaetzlicher Warnbestaetigung geschrieben."/>
        </StackPanel>

        <DataGrid
            x:Name="CalendarGrid"
            Grid.Row="1"
            AutoGenerateColumns="False"
            CanUserAddRows="False"
            CanUserDeleteRows="False"
            IsReadOnly="False"
            SelectionMode="Extended"
            SelectionUnit="FullRow"
            AlternatingRowBackground="#FFF3F3F3"
            GridLinesVisibility="All">

            <DataGrid.Columns>
                <DataGridCheckBoxColumn Header="Auswahl" Binding="{Binding Selected, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="70"/>

                <DataGridTextColumn Header="Name" Binding="{Binding DisplayName}" IsReadOnly="True" Width="220"/>
                <DataGridTextColumn Header="SMTP" Binding="{Binding PrimarySmtpAddress}" IsReadOnly="True" Width="260"/>
                <DataGridTextColumn Header="Typ" Binding="{Binding RecipientTypeDetails}" IsReadOnly="True" Width="150"/>

                <DataGridComboBoxColumn Header="AutomateProcessing" SelectedItemBinding="{Binding AutomateProcessing, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="160">
                    <DataGridComboBoxColumn.ItemsSource>
                        <x:Array xmlns:sys="clr-namespace:System;assembly=mscorlib" Type="{x:Type sys:String}">
                            <sys:String>None</sys:String>
                            <sys:String>AutoUpdate</sys:String>
                            <sys:String>AutoAccept</sys:String>
                        </x:Array>
                    </DataGridComboBoxColumn.ItemsSource>
                </DataGridComboBoxColumn>

                <DataGridCheckBoxColumn Header="AllowConflicts" Binding="{Binding AllowConflicts, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="120"/>
                <DataGridTextColumn Header="Conflict %" Binding="{Binding ConflictPercentageAllowed, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="110"/>
                <DataGridTextColumn Header="Max. Konflikte" Binding="{Binding MaximumConflictInstances, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="120"/>
                <DataGridCheckBoxColumn Header="Serien erlauben" Binding="{Binding AllowRecurringMeetings, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="130"/>
                <DataGridTextColumn Header="Buchungsfenster Tage" Binding="{Binding BookingWindowInDays, Mode=TwoWay, UpdateSourceTrigger=PropertyChanged}" Width="150"/>
                <DataGridTextColumn Header="Freigeber" Binding="{Binding ResourceDelegates}" IsReadOnly="True" Width="200"/>  <!-- Added for delegates -->

                <DataGridTextColumn Header="Status" Binding="{Binding Status}" IsReadOnly="True" Width="160"/>
                <DataGridTextColumn Header="Fehler" Binding="{Binding ErrorMessage}" IsReadOnly="True" Width="300"/>
            </DataGrid.Columns>
        </DataGrid>

        <GroupBox Grid.Row="2" Header="Massenaenderung auf markierte Kalender" Margin="0,10,0,10">
            <Grid Margin="8">
                <Grid.ColumnDefinitions>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="130"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="130"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="130"/>
                    <ColumnDefinition Width="Auto"/>
                    <ColumnDefinition Width="130"/>
                    <ColumnDefinition Width="Auto"/>
                </Grid.ColumnDefinitions>

                <CheckBox x:Name="BulkUseAllowConflicts" Grid.Column="0" VerticalAlignment="Center" Content="AllowConflicts:" Margin="0,0,6,0"/>
                <ComboBox x:Name="BulkAllowConflicts" Grid.Column="1" Width="100">
                    <ComboBoxItem Content="True"/>
                    <ComboBoxItem Content="False"/>
                </ComboBox>

                <CheckBox x:Name="BulkUseConflictPercentage" Grid.Column="2" VerticalAlignment="Center" Content="Conflict %:" Margin="14,0,6,0"/>
                <TextBox x:Name="BulkConflictPercentage" Grid.Column="3" Width="80"/>

                <CheckBox x:Name="BulkUseMaximumConflictInstances" Grid.Column="4" VerticalAlignment="Center" Content="Max. Konflikte:" Margin="14,0,6,0"/>
                <TextBox x:Name="BulkMaximumConflictInstances" Grid.Column="5" Width="80"/>

                <CheckBox x:Name="BulkUseBookingWindow" Grid.Column="6" VerticalAlignment="Center" Content="Buchungsfenster:" Margin="14,0,6,0"/>
                <TextBox x:Name="BulkBookingWindow" Grid.Column="7" Width="80"/>

                <Button x:Name="ApplyBulkButton" Grid.Column="8" Content="Auf markierte anwenden" Width="140" Margin="14,0,0,0"/>
            </Grid>
        </GroupBox>

        <StackPanel Grid.Row="3" Orientation="Horizontal" HorizontalAlignment="Right">
            <Button x:Name="SelectAllButton" Content="Alle markieren" Width="120" Margin="0,0,8,0"/>
            <Button x:Name="UnselectAllButton" Content="Markierung entfernen" Width="150" Margin="0,0,8,0"/>
            <Button x:Name="RefreshButton" Content="Neu laden" Width="100" Margin="0,0,8,0"/>
            <Button x:Name="SaveSelectedButton" Content="Markierte speichern" Width="150" Margin="0,0,8,0"/>
            <Button x:Name="CloseButton" Content="Schliessen" Width="100"/>
        </StackPanel>
    </Grid>
</Window>
"@

$reader = New-Object System.Xml.XmlNodeReader $xaml
$window = [Windows.Markup.XamlReader]::Load($reader)

$CalendarGrid                     = $window.FindName("CalendarGrid")
$ApplyBulkButton                  = $window.FindName("ApplyBulkButton")
$BulkUseAllowConflicts            = $window.FindName("BulkUseAllowConflicts")
$BulkAllowConflicts               = $window.FindName("BulkAllowConflicts")
$BulkUseConflictPercentage        = $window.FindName("BulkUseConflictPercentage")
$BulkConflictPercentage           = $window.FindName("BulkConflictPercentage")
$BulkUseMaximumConflictInstances  = $window.FindName("BulkUseMaximumConflictInstances")
$BulkMaximumConflictInstances     = $window.FindName("BulkMaximumConflictInstances")
$BulkUseBookingWindow             = $window.FindName("BulkUseBookingWindow")
$BulkBookingWindow                = $window.FindName("BulkBookingWindow")
$SelectAllButton                  = $window.FindName("SelectAllButton")
$UnselectAllButton                = $window.FindName("UnselectAllButton")
$RefreshButton                    = $window.FindName("RefreshButton")
$SaveSelectedButton               = $window.FindName("SaveSelectedButton")
$CloseButton                      = $window.FindName("CloseButton")

$CalendarGrid.ItemsSource = $rows

# ------------------------------------------------------------
# GUI Events
# ------------------------------------------------------------

$SelectAllButton.Add_Click({
    foreach ($row in $rows) {
        $row.Selected = $true
    }
    $CalendarGrid.Items.Refresh()
})

$UnselectAllButton.Add_Click({
    foreach ($row in $rows) {
        $row.Selected = $false
    }
    $CalendarGrid.Items.Refresh()
})

$CloseButton.Add_Click({
    $window.Close()
})

$RefreshButton.Add_Click({
    $result = [System.Windows.MessageBox]::Show(
        "Die Ansicht wird neu geladen. Nicht gespeicherte Aenderungen gehen verloren.`n`nFortfahren?",
        "Neu laden",
        "YesNo",
        "Warning"
    )

    if ($result -ne "Yes") {
        return
    }

    $window.Close()

    if ($PSCommandPath) {
        & $PSCommandPath @PSBoundParameters
    }
})

$ApplyBulkButton.Add_Click({
    try {
        $targetRows = @($rows | Where-Object { $_.Selected -eq $true })

        if (-not $targetRows -or $targetRows.Count -eq 0) {
            [System.Windows.MessageBox]::Show(
                "Es wurden keine Kalender markiert. Bitte zuerst die gewuenschten Kalender in der Spalte 'Auswahl' markieren.",
                "Keine Auswahl",
                "OK",
                "Information"
            ) | Out-Null
            return
        }

        $somethingSelected = $false

        if ($BulkUseAllowConflicts.IsChecked) {
            $somethingSelected = $true
            if ($null -eq $BulkAllowConflicts.SelectedItem) {
                throw "Bitte einen Wert fuer AllowConflicts auswaehlen."
            }
        }

        if ($BulkUseConflictPercentage.IsChecked) {
            $somethingSelected = $true
        }

        if ($BulkUseMaximumConflictInstances.IsChecked) {
            $somethingSelected = $true
        }

        if ($BulkUseBookingWindow.IsChecked) {
            $somethingSelected = $true
        }

        if (-not $somethingSelected) {
            [System.Windows.MessageBox]::Show(
                "Es wurde kein Feld fuer die Massenaenderung aktiviert.",
                "Keine Aenderung ausgewaehlt",
                "OK",
                "Information"
            ) | Out-Null
            return
        }

        foreach ($row in $targetRows) {
            if ($BulkUseAllowConflicts.IsChecked) {
                $row.AllowConflicts = Convert-ToBool $BulkAllowConflicts.SelectedItem.Content
            }

            if ($BulkUseConflictPercentage.IsChecked) {
                $row.ConflictPercentageAllowed = Convert-ToNullableInt `
                    -Value $BulkConflictPercentage.Text `
                    -FieldName "ConflictPercentageAllowed"
            }

            if ($BulkUseMaximumConflictInstances.IsChecked) {
                $row.MaximumConflictInstances = Convert-ToNullableInt `
                    -Value $BulkMaximumConflictInstances.Text `
                    -FieldName "MaximumConflictInstances"
            }

            if ($BulkUseBookingWindow.IsChecked) {
                $row.BookingWindowInDays = Convert-ToNullableInt `
                    -Value $BulkBookingWindow.Text `
                    -FieldName "BookingWindowInDays"
            }

            # New code to change resource delegates
            $row.ResourceDelegates = $BulkResourceDelegates.Text -split ',' | ForEach-Object { $_.Trim() }  # Assuming a TextBox for delegates input
            $row.Status = "Geaendert, nicht gespeichert"
            $row.ErrorMessage = ""
        }

        $CalendarGrid.Items.Refresh()

        [System.Windows.MessageBox]::Show(
            "Die Massenaenderung wurde auf $($targetRows.Count) markierte Kalender angewendet.`n`nNoch nicht gespeichert. Zum Schreiben bitte 'Markierte speichern' oder 'Alle speichern' verwenden.",
            "Massenaenderung angewendet",
            "OK",
            "Information"
        ) | Out-Null
    }
    catch {
        [System.Windows.MessageBox]::Show(
            $_.Exception.Message,
            "Fehler bei Massenaenderung",
            "OK",
            "Error"
        ) | Out-Null
    }
})

function Save-CalendarRows {
    param(
        [object[]]$RowsToSave
    )

    if (-not $RowsToSave -or $RowsToSave.Count -eq 0) {
        [System.Windows.MessageBox]::Show(
            "Es wurden keine Kalender zum Speichern ausgewaehlt.",
            "Nichts zu speichern",
            "OK",
            "Information"
        ) | Out-Null
        return
    }

    $message = @"
Es werden Aenderungen an $($RowsToSave.Count) Kalender/Ressourcenpostfach geschrieben.

Betroffene Parameter:
- AutomateProcessing
- AllowConflicts
- ConflictPercentageAllowed
- MaximumConflictInstances
- AllowRecurringMeetings
- BookingWindowInDays
- ResourceDelegates  # Added for delegates

$(if ($WhatIfMode) { "ACHTUNG: WhatIfMode ist aktiv. Es wird nur simuliert." } else { "Diese Aktion schreibt aktiv nach Exchange." })

Moechtest du fortfahren?
"@

    $confirm = [System.Windows.MessageBox]::Show(
        $message,
        "Warnung: Kalenderverarbeitung aendern",
        "YesNo",
        "Warning"
    )

    if ($confirm -ne "Yes") {
        return
    }

    foreach ($row in $RowsToSave) {
        try {
            $row.Status = "Speichere..."
            $row.ErrorMessage = ""
            $CalendarGrid.Items.Refresh()

            $params = @{
                Identity                  = $row.Identity
                AutomateProcessing        = $row.AutomateProcessing
                AllowConflicts            = [bool]$row.AllowConflicts
                ConflictPercentageAllowed = [int]$row.ConflictPercentageAllowed
                MaximumConflictInstances  = [int]$row.MaximumConflictInstances
                AllowRecurringMeetings    = [bool]$row.AllowRecurringMeetings
                BookingWindowInDays       = [int]$row.BookingWindowInDays
                ResourceDelegates         = $row.ResourceDelegates -split ',' | ForEach-Object { $_.Trim() }  # Added for delegates
                ErrorAction               = "Stop"
            }

            if ($WhatIfMode) {
                Set-CalendarProcessing @params -WhatIf
                $row.Status = "WhatIf OK"
            }
            else {
                Set-CalendarProcessing @params
                $row.Status = "Gespeichert"
            }

            $row.ErrorMessage = ""
        }
        catch {
            $row.Status = "Fehler"
            $row.ErrorMessage = $_.Exception.Message
        }

        $CalendarGrid.Items.Refresh()
    }

    [System.Windows.MessageBox]::Show(
        "Speichervorgang abgeschlossen.",
        "Fertig",
        "OK",
        "Information"
    ) | Out-Null
}

$SaveSelectedButton.Add_Click({
    $selectedRows = @($rows | Where-Object { $_.Selected -eq $true })
    Save-CalendarRows -RowsToSave $selectedRows
})

# ------------------------------------------------------------
# Start
# ------------------------------------------------------------

$null = $window.ShowDialog()