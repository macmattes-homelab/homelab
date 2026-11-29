# =========================================================
# Homelab Development Setup (Windows, user-only)
# =========================================================

$ErrorActionPreference = "Stop"

# ----------------- Konfiguration -------------------------
$ROOT   = "$env:USERPROFILE\Software"
$BIN    = "$ROOT\bin"
$PYDIR  = "$ROOT\python"
$PY_VER = "3.11.8"

$VENV_NAME = "venv-py311-homelab-dev"
$VENV      = "$ROOT\$VENV_NAME"

$PY_ZIP = "python-$PY_VER-embed-amd64.zip"
$PY_URL = "https://www.python.org/ftp/python/$PY_VER/$PY_ZIP"

$VAULT_VER = "1.21.2"
$VAULT_ZIP = "vault_${VAULT_VER}_windows_amd64.zip"
$VAULT_URL = "https://releases.hashicorp.com/vault/$VAULT_VER/$VAULT_ZIP"

$HOMELAB_REPO = "git+ssh://git@ssh.github.com/macmattes-homelab:56345/homelab/homelab.git@main"

# ----------------- Helper -------------------------------
function Info($m){ Write-Host "[INFO] $m" }
function Ok($m){ Write-Host "[OK]   $m" }

# ----------------- Verzeichnisse -------------------------
New-Item -ItemType Directory -Force -Path $ROOT, $BIN | Out-Null

Write-Host ""
Write-Host "------------------------------------------------"
Write-Host " Homelab Development Setup (Windows, User-only)"
Write-Host " Python : $PY_VER"
Write-Host " Venv   : $VENV_NAME"
Write-Host " Root   : $ROOT"
Write-Host "------------------------------------------------"
Write-Host ""

# ----------------- ExecutionPolicy -----------------------
if ((Get-ExecutionPolicy -Scope CurrentUser) -ne "RemoteSigned") {
    Info "Setting ExecutionPolicy (CurrentUser = RemoteSigned)"
    Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force
} else {
    Ok "ExecutionPolicy already RemoteSigned"
}

# ----------------- Python -------------------------------
$pythonExe = "$PYDIR\python.exe"

if (-not (Test-Path $pythonExe)) {
    Info "Installing portable Python $PY_VER"

    $zip = "$env:TEMP\$PY_ZIP"
    Invoke-WebRequest $PY_URL -OutFile $zip
    Expand-Archive $zip $PYDIR -Force

    $stdlibZip = Join-Path $PYDIR "python311.zip"
    if (Test-Path $stdlibZip) {
        Expand-Archive $stdlibZip (Join-Path $PYDIR "Lib") -Force
        Remove-Item $stdlibZip
    }

@"
.
Lib
Lib\site-packages
"@ | Set-Content (Join-Path $PYDIR "python311._pth") -Encoding ASCII

    Ok "Python installed"
}

$env:PATH = "$PYDIR;$env:PATH"

# ----------------- pip ----------------------------------
if (-not (Test-Path "$PYDIR\Scripts\pip.exe")) {
    Info "Installing pip"
    Invoke-WebRequest https://bootstrap.pypa.io/get-pip.py -OutFile "$env:TEMP\get-pip.py"
    & $pythonExe "$env:TEMP\get-pip.py" --no-warn-script-location
}

# ----------------- Git ----------------------------------
$gitExe = "$BIN\git\cmd\git.exe"

if (-not (Test-Path $gitExe)) {
    Info "Installing portable Git"

    $gitUrl = "https://github.com/git-for-windows/git/releases/download/v2.53.0-rc1.windows.1/PortableGit-2.53.0-rc1-64-bit.7z.exe"
    $gitOut = "$env:TEMP\PortableGit.7z.exe"

    & curl.exe -L --fail --output $gitOut $gitUrl
    New-Item -ItemType Directory -Force -Path "$BIN\git" | Out-Null
    Start-Process $gitOut "-y -o`"$BIN\git`"" -Wait

    Ok "Git installed"
}

$env:PATH = "$BIN\git\cmd;$env:PATH"

# ----------------- Vault CLI ----------------------------
$vaultDir = "$BIN\vault"
$vaultExe = "$vaultDir\vault.exe"

if (-not (Test-Path $vaultExe)) {
    Info "Installing Vault CLI $VAULT_VER"

    $zip = "$env:TEMP\$VAULT_ZIP"
    Invoke-WebRequest $VAULT_URL -OutFile $zip
    New-Item -ItemType Directory -Force -Path $vaultDir | Out-Null
    Expand-Archive $zip $vaultDir -Force

    if (-not (Test-Path $vaultExe)) {
        throw "Vault installation failed"
    }

    Ok "Vault CLI installed"
}

# ----------------- Git Identity -------------------------
$gitUser  = git config --global --get user.name
$gitEmail = git config --global --get user.email

if (-not $gitUser)  {
    $gitUser = Read-Host "Enter git user.name"
    git config --global user.name "$gitUser"
}
if (-not $gitEmail) {
    $gitEmail = Read-Host "Enter git user.email"
    git config --global user.email "$gitEmail"
}

Ok "Git identity configured"

# ----------------- SSH ----------------------------------
$sshDir = "$env:USERPROFILE\.ssh"
$sshKey = "$sshDir\id_ed25519"
$sshPub = "$sshKey.pub"

New-Item -ItemType Directory -Force -Path $sshDir | Out-Null

if (-not (Test-Path $sshKey)) {
    Info "Generating SSH key (ed25519)"
    Write-Host "Press ENTER for all ssh-keygen prompts"
    & ssh-keygen -t ed25519 -f $sshKey -C "$gitEmail ($env:USERNAME@$env:COMPUTERNAME)"

    if (-not (Test-Path $sshPub)) {
        throw "SSH key generation failed"
    }
    Ok "SSH key generated"
} else {
    Ok "SSH key already exists"
}

Write-Host ""
Write-Host "================================================"
Write-Host " COPY THIS SSH KEY INTO GITEA"
Write-Host "================================================"
Get-Content $sshPub
Write-Host ""
Read-Host "Press ENTER once the key is added to Gitea"

# ----------------- Virtualenv ---------------------------
if (-not (Test-Path $VENV)) {
    Info "Creating virtualenv $VENV_NAME"
    & $pythonExe -m pip install --upgrade virtualenv
    & $pythonExe -m virtualenv $VENV
}
Ok "Virtualenv ready"

# ----------------- Poetry -------------------------------
Info "Installing Poetry into virtualenv"
& "$VENV\Scripts\python.exe" -m pip install poetry
Ok "Poetry installed"

# ----------------- homelab ------------------------------
Info "Installing homelab package (non-editable)"
& "$VENV\Scripts\python.exe" -m pip install $HOMELAB_REPO

& "$VENV\Scripts\python.exe" -c `
"import homelab, pandas, numpy; print('homelab OK:', homelab.__file__)"

Ok "homelab and dependencies installed"

# ----------------- pytest (baseline dev tool) -----------------
Info "Installing pytest into virtualenv (baseline dev tool)"
& "$VENV\Scripts\python.exe" -m pip install pytest
Ok "pytest installed"

# ----------------- ps-startup ---------------------------
$startup = "$ROOT\ps-startup.ps1"

@"
# Homelab PowerShell bootstrap

Set-Alias which where.exe
Set-Alias wherebin where.exe

`$ROOT  = "`$env:USERPROFILE\Software"
`$BIN   = "`$ROOT\bin"
`$PYDIR = "`$ROOT\python"
`$VENV  = "`$ROOT\$VENV_NAME"

if (`$env:HOMELAB_BOOTSTRAPPED -eq "1") { return }
`$env:HOMELAB_BOOTSTRAPPED = "1"

foreach (`$p in @(
    `$PYDIR,
    "`$PYDIR\Scripts",
    "`$BIN\git\cmd",
    "`$BIN\vault",
    "`$VENV\Scripts"
)) {
    if ((Test-Path `$p) -and (`$env:PATH -notlike "*`$p*")) {
        `$env:PATH = "`$p;`$env:PATH"
    }
}

. "`$VENV\Scripts\Activate.ps1"

function global:prompt {
    "($VENV_NAME) `$PWD> "
}
"@ | Set-Content $startup -Encoding UTF8

Ok "ps-startup.ps1 written"

# ----------------- Profile Hinweis ----------------------
Write-Host ""
Write-Host "================================================"
Write-Host " ONE-TIME MANUAL STEP"
Write-Host "================================================"
Write-Host ""
Write-Host "Run the following ONCE in a new PowerShell window:"
Write-Host ""
Write-Host 'if (!(Test-Path $PROFILE)) { New-Item -ItemType File -Path $PROFILE -Force }'
Write-Host 'Add-Content $PROFILE @'''
Write-Host '# --- Homelab auto-bootstrap ---'
Write-Host '$startup = "$env:USERPROFILE\Software\ps-startup.ps1"'
Write-Host '. $startup'
Write-Host '''@'
Write-Host ""

Start-Process powershell.exe
Read-Host "Press ENTER once you have executed the command"

# ----------------- Done ---------------------------------
Write-Host ""
Ok "SETUP COMPLETED"
Write-Host "Close ALL PowerShell / VS Code windows."
Write-Host "Open a new PowerShell – homelab dev environment is ready."
Write-Host ""
