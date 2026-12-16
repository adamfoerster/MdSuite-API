# Installs the `mdsuite` command (Windows). Usage: .\install.ps1  [-Uninstall]
param([switch]$Uninstall)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

# Pick the first interpreter that is Python >= 3.8 (`python` may be 2.x, or an old 3.x).
$check = "import sys; sys.exit(0 if sys.version_info >= (3,8) else 1)"
$py = $null; $found = @()
foreach ($c in @("python", "python3", "py")) {
    $cmd = Get-Command $c -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $cmd) { continue }
    $extra = @(); if ($c -eq "py") { $extra = @("-3") }
    $v = (& $cmd.Source @extra -c "import sys; print('%d.%d.%d' % sys.version_info[:3])" 2>&1 | Out-String).Trim()
    if ($LASTEXITCODE -ne 0) { continue }   # e.g. the Microsoft Store stub
    $found += "$c ($v)"
    & $cmd.Source @extra -c $check
    if ($LASTEXITCODE -eq 0) { $py = [pscustomobject]@{ Source = $cmd.Source; Args = $extra; Version = $v }; break }
}
if (-not $py) {
    $seen = if ($found) { " Encontrado: " + ($found -join ", ") + "." } else { "" }
    throw "Python 3.8+ nao encontrado.$seen Instale em https://www.python.org/downloads/"
}
Write-Host "Usando Python $($py.Version) ($($py.Source))"

$pipx = Get-Command pipx -ErrorAction SilentlyContinue
if ($Uninstall) {
    if ($pipx) { pipx uninstall mdsuite-api } else { & $py.Source @($py.Args) -m pip uninstall -y mdsuite-api }
    Write-Host "Removido. (A configuracao em $env:APPDATA\mdsuite foi mantida.)"
    return
}

if ($pipx) {
    pipx install --force $root
} else {
    & $py.Source @($py.Args) -m pip install --user --upgrade --force-reinstall $root
}
if ($LASTEXITCODE -ne 0) { throw "Falha na instalacao." }

# Make sure the scripts folder is on the user's PATH so `mdsuite` works from any terminal.
if (-not $pipx) {
    $scripts = & $py.Source @($py.Args) -c "import sysconfig; print(sysconfig.get_path('scripts', 'nt_user'))"
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    if (($userPath -split ";") -notcontains $scripts) {
        [Environment]::SetEnvironmentVariable("Path", "$userPath;$scripts".Trim(";"), "User")
        $env:Path += ";$scripts"
        Write-Host "Adicionado ao PATH do usuario: $scripts (abra um novo terminal)."
    }
}

Write-Host ""
Write-Host "Pronto! Rode 'mdsuite' -- na primeira vez ele pergunta as pastas dos apps."
Write-Host "Reconfigurar: mdsuite config   |   Ajuda: mdsuite --help"
