param([string]$Game = 'D:\Software\Steam\steamapps\common\Prototype', [switch]$AcceptRisk, [string]$Package)
$ErrorActionPreference = 'Stop'
if (-not $Package) {
    $project = Get-Item -LiteralPath $PSScriptRoot
    $Package = Join-Path $PSScriptRoot 'build\package'
    if ($project.Name -eq 'PrototypeZh' -and $project.Parent.Name -eq 'source') {
        $Package = Join-Path $project.Parent.Parent.FullName 'work\PrototypeZh\build-0.2.14\package'
    }
}
$options = @()
if ($AcceptRisk) { $options += '--accept-risk' }
& python (Join-Path $PSScriptRoot 'packaging\release_install.py') install --game $Game --package $Package @options
if ($LASTEXITCODE -eq 2) { return }
if ($LASTEXITCODE -ne 0) { throw 'PrototypeZh installation failed. See the specific error above.' }
