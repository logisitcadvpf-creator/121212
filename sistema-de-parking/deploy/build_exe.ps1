#Requires -Version 5
<#
.SYNOPSIS
    Compila deploy\bootstrap.ps1 a un ejecutable bootstrap.exe (doble clic).

.DESCRIPTION
    Usa el módulo ps2exe. El .exe pide elevación (UAC) automáticamente porque el
    bootstrap requiere Administrador. Generás el .exe UNA vez (acá o en tu PC) y lo
    llevás a la máquina nueva junto con el repo (o con -RepoUrl embebido).

    Correr en PowerShell (no requiere admin para compilar).
#>

[CmdletBinding()]
param(
    [string]$Source = (Join-Path $PSScriptRoot 'bootstrap.ps1'),
    [string]$Output = (Join-Path $PSScriptRoot 'bootstrap.exe')
)

$ErrorActionPreference = 'Stop'

if (-not (Get-Module -ListAvailable -Name ps2exe)) {
    Write-Host "Instalando módulo ps2exe (CurrentUser)..." -ForegroundColor Cyan
    Install-Module ps2exe -Scope CurrentUser -Force
}
Import-Module ps2exe

Write-Host "Compilando $Source -> $Output ..." -ForegroundColor Cyan
Invoke-PS2EXE -InputFile $Source -OutputFile $Output `
    -requireAdmin `
    -title 'Instalador Parking' `
    -description 'Bootstrap e instalación de parking-rottec' `
    -company 'Rottec' `
    -noConsole:$false

Write-Host "Listo: $Output" -ForegroundColor Green
Write-Host "Probar (desde el repo ya clonado):  .\deploy\bootstrap.exe" -ForegroundColor White
