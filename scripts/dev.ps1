<#
.SYNOPSIS
    Start the dubbing app (FastAPI backend on port 8000 + Next.js frontend on port 3000) with one command.

.DESCRIPTION
    - Reloads PATH from the registry, so a freshly installed Node.js or FFmpeg is found without
      opening a new terminal.
    - Checks ffmpeg, ffprobe, node, npm and the Python environment, and prints a fix for each
      missing one.
    - Creates backend\.env from backend\.env.example if it is missing.
    - Starts the backend and the frontend, waits until both answer (up to 120 s), opens the browser.
    - Ctrl+C stops both, including every process they started (npm starts node, which starts more).

    Works in Windows PowerShell 5.1 and PowerShell 7.

.PARAMETER Mock
    Run with DUBBING_MOCK=1: every paid or network step is replaced by a local stand-in, so no API
    keys are needed (the voice becomes a test tone and the lips are left as they are).

.PARAMETER Install
    Create backend\.venv if it is missing and pip install backend\requirements.txt into it, and run
    npm install in frontend if frontend\node_modules is missing.

.PARAMETER NoBrowser
    Don't open the browser when the app is ready.

.PARAMETER CheckOnly
    Only check the prerequisites (installing them first with -Install), then exit without starting
    anything. Without -Install this changes no files.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1 -Install -Mock

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1
#>
[CmdletBinding()]
param(
    [switch]$Mock,
    [switch]$Install,
    [switch]$NoBrowser,
    [switch]$CheckOnly
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = 'Stop'

$Root            = Split-Path -Parent $PSScriptRoot
$BackendDir      = Join-Path $Root 'backend'
$FrontendDir     = Join-Path $Root 'frontend'
$VenvDir         = Join-Path $BackendDir '.venv'
$VenvPython      = Join-Path $VenvDir 'Scripts\python.exe'
$Requirements    = Join-Path $BackendDir 'requirements.txt'
$EnvFile         = Join-Path $BackendDir '.env'
$EnvExample      = Join-Path $BackendDir '.env.example'
$PackageJson     = Join-Path $FrontendDir 'package.json'
$NodeModules     = Join-Path $FrontendDir 'node_modules'
$BackendPort     = 8000
$FrontendPort    = 3000
$ApiUrl          = "http://localhost:$BackendPort"
$HealthUrl       = "$ApiUrl/api/health"
$FrontendUrl     = "http://localhost:$FrontendPort"
$StartTimeoutSec = 120
$Rerun           = 'powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\dev.ps1'

$script:Problems = New-Object System.Collections.ArrayList

# ------------------------------------------------------------------------------------------ output

function Write-Step([string]$Text) {
    Write-Host ''
    Write-Host "==> $Text" -ForegroundColor Cyan
}

function Write-Ok([string]$Text) { Write-Host "    ok       $Text" -ForegroundColor Green }

function Write-Hint([string]$Text) { Write-Host "    warning  $Text" -ForegroundColor Yellow }

function Add-Problem {
    param([string]$What, [string[]]$Fix)
    [void]$script:Problems.Add($What)
    Write-Host "    MISSING  $What" -ForegroundColor Red
    foreach ($line in $Fix) { Write-Host "             fix: $line" -ForegroundColor Yellow }
}

# ----------------------------------------------------------------------------------- environment

function Update-SessionPath {
    # Machine PATH, then User PATH, then whatever this session added; no duplicates.
    $parts = New-Object System.Collections.ArrayList
    $seen = @{}
    $sources = @(
        [Environment]::GetEnvironmentVariable('Path', 'Machine'),
        [Environment]::GetEnvironmentVariable('Path', 'User'),
        $env:Path
    )
    foreach ($source in $sources) {
        if (-not $source) { continue }
        foreach ($entry in $source.Split(';')) {
            $trimmed = $entry.Trim()
            if ($trimmed -eq '') { continue }
            $key = $trimmed.TrimEnd('\').ToLowerInvariant()
            if (-not $seen.ContainsKey($key)) {
                $seen[$key] = $true
                [void]$parts.Add($trimmed)
            }
        }
    }
    $env:Path = $parts -join ';'
}

function Read-DotEnv([string]$Path) {
    # Minimal KEY=VALUE reader (comments, blank lines, optional quotes, "export " prefix).
    $values = @{}
    if (-not (Test-Path -LiteralPath $Path)) { return $values }
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $text = $line.Trim()
        if ($text -eq '' -or $text.StartsWith('#')) { continue }
        if ($text.StartsWith('export ')) { $text = $text.Substring(7).Trim() }
        $eq = $text.IndexOf('=')
        if ($eq -lt 1) { continue }
        $name = $text.Substring(0, $eq).Trim()
        $value = $text.Substring($eq + 1).Trim()
        $quoted = $value.Length -ge 2 -and (
            ($value.StartsWith('"') -and $value.EndsWith('"')) -or
            ($value.StartsWith("'") -and $value.EndsWith("'")))
        if ($quoted) {
            $value = $value.Substring(1, $value.Length - 2)
        } else {
            $hash = $value.IndexOf(' #')
            if ($hash -ge 0) { $value = $value.Substring(0, $hash).TrimEnd() }
        }
        $values[$name] = $value
    }
    return $values
}

function Get-Setting([hashtable]$DotEnv, [string]$Name, [string]$Default) {
    # Same precedence as the backend: a real environment variable wins over backend\.env.
    $fromEnv = [Environment]::GetEnvironmentVariable($Name)
    if ($fromEnv) { return $fromEnv }
    if ($DotEnv.ContainsKey($Name) -and $DotEnv[$Name] -ne '') { return $DotEnv[$Name] }
    return $Default
}

function Resolve-Executable([string]$NameOrPath) {
    if (-not $NameOrPath) { return $null }
    if ([System.IO.Path]::IsPathRooted($NameOrPath)) {
        if (Test-Path -LiteralPath $NameOrPath -PathType Leaf) { return $NameOrPath }
        return $null
    }
    $command = Get-Command $NameOrPath -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($command) { return $command.Path }
    return $null
}

function Get-NativeOutput([string]$FilePath, [string[]]$Arguments) {
    # Runs a program and returns its trimmed stdout, or $null if it fails.
    $ErrorActionPreference = 'Continue'
    try {
        $output = & $FilePath @Arguments 2>$null
        if ($LASTEXITCODE -ne 0) { return $null }
        return (($output | Out-String).Trim())
    } catch {
        return $null
    }
}

function Invoke-Checked([string]$Description, [scriptblock]$Block) {
    # Runs a native command (pip, npm, ...) and throws if it exits with a non-zero code.
    $ErrorActionPreference = 'Continue'
    & $Block
    if ($LASTEXITCODE -ne 0) { throw "$Description failed (exit code $LASTEXITCODE). See the output above." }
}

function Find-BasePython {
    # A Python 3.11+ to create backend\.venv with: the py launcher first, then python on PATH.
    $candidates = @(
        @{ File = 'py'; Args = @('-3.13') },
        @{ File = 'py'; Args = @('-3.12') },
        @{ File = 'py'; Args = @('-3.11') },
        @{ File = 'py'; Args = @('-3') },
        @{ File = 'python'; Args = @() },
        @{ File = 'python3'; Args = @() }
    )
    foreach ($candidate in $candidates) {
        $exe = Resolve-Executable $candidate.File
        if (-not $exe) { continue }
        $probe = @($candidate.Args) + @('-c', "import sys; print('%d.%d' % sys.version_info[:2])")
        $version = Get-NativeOutput $exe $probe
        if ($version -match '^(\d+)\.(\d+)$') {
            if ([int]$Matches[1] -eq 3 -and [int]$Matches[2] -ge 11) {
                return [pscustomobject]@{ File = $exe; Args = @($candidate.Args); Version = $version }
            }
        }
    }
    return $null
}

# ------------------------------------------------------------------------------------- network

function Test-PortInUse([int]$Port) {
    foreach ($address in @('127.0.0.1', '::1')) {
        $client = $null
        try {
            $ip = [System.Net.IPAddress]::Parse($address)
            $client = New-Object System.Net.Sockets.TcpClient -ArgumentList $ip.AddressFamily
            $task = $client.ConnectAsync($ip, $Port)
            if ($task.Wait(500) -and $client.Connected) { return $true }
        } catch {
            # Refused or IPv6 disabled: nothing listens there.
        } finally {
            if ($client) { $client.Close() }
        }
    }
    return $false
}

function Get-HttpStatus([string]$Url, [int]$TimeoutSec) {
    # Returns @{Status = HTTP code, or 0 if nothing answered; Text = what to show the user}.
    $response = $null
    try {
        $request = [System.Net.WebRequest]::Create($Url)
        $request.Method = 'GET'
        $request.Proxy = $null
        $request.AllowAutoRedirect = $false
        $request.Timeout = $TimeoutSec * 1000
        $request.ReadWriteTimeout = $TimeoutSec * 1000
        $response = $request.GetResponse()
        $code = [int]$response.StatusCode
        return [pscustomobject]@{ Status = $code; Text = "HTTP $code" }
    } catch {
        $ex = $_.Exception
        while ($ex -and -not ($ex -is [System.Net.WebException])) { $ex = $ex.InnerException }
        if ($ex -and $ex.Response) {
            $response = $ex.Response
            $code = [int]$response.StatusCode
            return [pscustomobject]@{ Status = $code; Text = "HTTP $code" }
        }
        $message = $_.Exception.Message
        if ($ex) { $message = $ex.Message }
        return [pscustomobject]@{ Status = 0; Text = $message }
    } finally {
        if ($response) { $response.Close() }
    }
}

# ----------------------------------------------------------------------------------- processes

function Start-DevProcess {
    param(
        [string]$Name,
        [string]$FilePath,
        [string]$Arguments,
        [string]$WorkingDirectory,
        [hashtable]$Environment,
        [int]$GraceSec = 0
    )
    # Shares this console (logs appear here), gets its own environment variables.
    $info = New-Object System.Diagnostics.ProcessStartInfo
    $info.FileName = $FilePath
    $info.Arguments = $Arguments
    $info.WorkingDirectory = $WorkingDirectory
    $info.UseShellExecute = $false
    foreach ($key in $Environment.Keys) { $info.EnvironmentVariables[$key] = [string]$Environment[$key] }
    $process = [System.Diagnostics.Process]::Start($info)
    return [pscustomobject]@{
        Name      = $Name
        Process   = $process
        Id        = $process.Id
        StartTime = $process.StartTime
        GraceSec  = $GraceSec
        Snapshot  = @()
    }
}

function Get-ProcessTree([int]$RootId, [datetime]$RootStartTime) {
    # All live descendants of a process, found through their parent ids. A child must have been
    # created after its parent, which filters out unrelated processes whose parent id was reused.
    $ErrorActionPreference = 'SilentlyContinue'
    $all = @(Get-CimInstance -ClassName Win32_Process -Property ProcessId, ParentProcessId, CreationDate)
    $byParent = @{}
    foreach ($p in $all) {
        $parentId = [int]$p.ParentProcessId
        if (-not $byParent.ContainsKey($parentId)) { $byParent[$parentId] = New-Object System.Collections.ArrayList }
        [void]$byParent[$parentId].Add($p)
    }
    $found = New-Object System.Collections.ArrayList
    $queue = New-Object System.Collections.Queue
    $queue.Enqueue([pscustomobject]@{ Id = $RootId; StartTime = $RootStartTime })
    while ($queue.Count -gt 0) {
        $parent = $queue.Dequeue()
        $kids = $byParent[[int]$parent.Id]
        if (-not $kids) { continue }
        foreach ($kid in $kids) {
            $kidId = [int]$kid.ProcessId
            if ($kidId -eq $parent.Id -or $null -eq $kid.CreationDate) { continue }
            if ($kid.CreationDate -lt $parent.StartTime.AddSeconds(-1)) { continue }
            $entry = [pscustomobject]@{ Id = $kidId; StartTime = $kid.CreationDate }
            [void]$found.Add($entry)
            $queue.Enqueue($entry)
        }
    }
    return $found.ToArray()
}

function Stop-ProcessIfSame($Entry) {
    # Kills a recorded process, unless its id now belongs to a different (newer) process.
    try {
        $process = Get-Process -Id $Entry.Id -ErrorAction Stop
        if ([math]::Abs(($process.StartTime - $Entry.StartTime).TotalSeconds) -gt 1) { return }
        Stop-Process -Id $Entry.Id -Force -ErrorAction Stop
    } catch {
        # Already gone, or not ours to stop.
    }
}

function Stop-DevChildren([System.Collections.ArrayList]$Children, [bool]$Graceful) {
    $ErrorActionPreference = 'SilentlyContinue'
    Write-Step 'Stopping the backend and the frontend'
    if ($Graceful) {
        # Ctrl+C also reached the children (they share this console): let the backend finish
        # its own clean shutdown for a few seconds before anything is forced.
        foreach ($child in $Children) {
            if ($child.GraceSec -gt 0 -and -not $child.Process.HasExited) {
                [void]$child.Process.WaitForExit($child.GraceSec * 1000)
            }
        }
    }
    foreach ($child in $Children) {
        try {
            $tree = @(Get-ProcessTree -RootId $child.Id -RootStartTime $child.StartTime) + @($child.Snapshot)
            if (-not $child.Process.HasExited) { & taskkill.exe /PID $child.Id /T /F *> $null }
            foreach ($entry in $tree) { Stop-ProcessIfSame $entry }
            Write-Ok "$($child.Name) stopped"
        } catch {
            Write-Hint "could not stop the $($child.Name) (PID $($child.Id)): $($_.Exception.Message)"
        }
    }
}

function Wait-ForServers([System.Collections.ArrayList]$Children, [object[]]$Targets, [int]$TimeoutSec) {
    $started = Get-Date
    while ($true) {
        foreach ($child in $Children) {
            if ($child.Process.HasExited) {
                Write-Host ("    FAILED   the {0} exited during startup (exit code {1}); see its log above." -f `
                    $child.Name, $child.Process.ExitCode) -ForegroundColor Red
                return $false
            }
        }
        foreach ($target in @($Targets | Where-Object { -not $_.Ready })) {
            $result = Get-HttpStatus -Url $target.Url -TimeoutSec 5
            if ($result.Status -ge $target.MinStatus -and $result.Status -le $target.MaxStatus) {
                $target.Ready = $true
                Write-Ok ("{0} answers at {1} after {2} s" -f $target.Name, $target.Url,
                    [int]((Get-Date) - $started).TotalSeconds)
            } else {
                $target.Last = $result.Text
            }
        }
        $pending = @($Targets | Where-Object { -not $_.Ready })
        if ($pending.Count -eq 0) { return $true }
        if (((Get-Date) - $started).TotalSeconds -ge $TimeoutSec) {
            foreach ($target in $pending) {
                Write-Host ("    FAILED   the {0} did not answer at {1} within {2} s (last result: {3})" -f `
                    $target.Name, $target.Url, $TimeoutSec, $target.Last) -ForegroundColor Red
                Write-Host "             $($target.Hint)" -ForegroundColor Yellow
            }
            return $false
        }
        Start-Sleep -Seconds 1
    }
}

# Dot-sourcing the script (". .\scripts\dev.ps1") only loads the functions above.
if ($MyInvocation.InvocationName -eq '.') { return }

# ---------------------------------------------------------------------------------------- main

$exitCode = 0
$children = New-Object System.Collections.ArrayList
$interrupted = $true   # stays $true only if Ctrl+C ends the script (that skips catch, runs finally)

try {
    do {
        $modeText = 'real APIs, keys from backend\.env'
        if ($Mock) { $modeText = 'MOCK (DUBBING_MOCK=1, no API keys needed)' }
        Write-Host "Dubbing studio dev runner - $modeText" -ForegroundColor White

        Write-Step 'Reloading PATH from the registry'
        Update-SessionPath
        Write-Ok 'PATH = Machine + User + this session'

        Write-Step 'Checking the project'
        if (-not (Test-Path -LiteralPath $Requirements)) {
            Add-Problem "backend\requirements.txt not found (looked in $BackendDir)" @(
                'run the script from a complete copy of the project (scripts\ next to backend\ and frontend\)')
        }
        if (-not (Test-Path -LiteralPath $PackageJson)) {
            Add-Problem "frontend\package.json not found (looked in $FrontendDir)" @(
                'run the script from a complete copy of the project (scripts\ next to backend\ and frontend\)')
        }
        if (Test-Path -LiteralPath $EnvFile) {
            Write-Ok 'backend\.env'
        } elseif (-not (Test-Path -LiteralPath $EnvExample)) {
            Write-Hint 'backend\.env.example not found; the backend will run with its built-in defaults.'
        } elseif ($CheckOnly -and -not $Install) {
            Write-Hint 'backend\.env is missing; a normal run copies it from backend\.env.example.'
        } else {
            Copy-Item -LiteralPath $EnvExample -Destination $EnvFile
            Write-Ok 'created backend\.env from backend\.env.example (put your API keys there, or use -Mock)'
        }
        $dotEnv = Read-DotEnv $EnvFile
        if ($dotEnv.Count -eq 0) { $dotEnv = Read-DotEnv $EnvExample }

        Write-Step 'Checking the tools'
        $ffmpeg = Resolve-Executable (Get-Setting $dotEnv 'FFMPEG_PATH' 'ffmpeg')
        if ($ffmpeg) { Write-Ok "ffmpeg   $ffmpeg" } else {
            Add-Problem 'ffmpeg not found' @(
                'winget install --id Gyan.FFmpeg -e',
                'then run this script again (it reloads PATH, so no new terminal is needed)',
                'or set FFMPEG_PATH in backend\.env to the full path of ffmpeg.exe')
        }
        $ffprobe = Resolve-Executable (Get-Setting $dotEnv 'FFPROBE_PATH' 'ffprobe')
        if ($ffprobe) { Write-Ok "ffprobe  $ffprobe" } else {
            Add-Problem 'ffprobe not found (it comes with FFmpeg)' @(
                'winget install --id Gyan.FFmpeg -e',
                'or set FFPROBE_PATH in backend\.env to the full path of ffprobe.exe')
        }
        $node = Resolve-Executable 'node.exe'
        $npmCmd = Resolve-Executable 'npm.cmd'
        if ($node) {
            $nodeVersion = Get-NativeOutput $node @('--version')
            Write-Ok "node     $nodeVersion  $node"
            if ($nodeVersion -match '^v(\d+)\.(\d+)') {
                $major = [int]$Matches[1]; $minor = [int]$Matches[2]
                if ($major -lt 20 -or ($major -eq 20 -and $minor -lt 9)) {
                    Write-Hint "Next.js needs Node.js 20.9 or newer (found $nodeVersion). Fix: winget install --id OpenJS.NodeJS.LTS -e"
                }
            }
        } else {
            Add-Problem 'node not found (Node.js 20.9 or newer)' @(
                'winget install --id OpenJS.NodeJS.LTS -e',
                'then run this script again (it reloads PATH, so no new terminal is needed)')
        }
        if ($npmCmd) { Write-Ok "npm.cmd  $npmCmd" } elseif ($node) {
            Add-Problem 'npm.cmd not found next to Node.js' @('reinstall Node.js: winget install --id OpenJS.NodeJS.LTS -e')
        }

        Write-Step 'Checking the Python environment (backend\.venv)'
        $venvExists = Test-Path -LiteralPath $VenvPython
        if ($Install -and (Test-Path -LiteralPath $Requirements)) {
            if (-not $venvExists) {
                $basePython = Find-BasePython
                if ($basePython) {
                    Write-Step "Creating backend\.venv with Python $($basePython.Version) ($($basePython.File))"
                    $basePythonExe = $basePython.File
                    $pyArgs = @($basePython.Args) + @('-m', 'venv', $VenvDir)
                    Invoke-Checked 'Creating backend\.venv' { & $basePythonExe @pyArgs }
                    $venvExists = Test-Path -LiteralPath $VenvPython
                } else {
                    Add-Problem 'Python 3.11 or newer not found (needed to create backend\.venv)' @(
                        'winget install --id Python.Python.3.13 -e',
                        "then run: $Rerun -Install")
                }
            }
            if ($venvExists) {
                Write-Step 'Installing the backend packages (pip install -r backend\requirements.txt)'
                Invoke-Checked 'pip install' {
                    & $VenvPython -m pip install --disable-pip-version-check -r $Requirements
                }
            }
        }
        if (-not $venvExists) {
            if (-not $Install) {
                Add-Problem 'backend\.venv not found' @(
                    "$Rerun -Install",
                    'or by hand: cd backend; python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt')
            }
        } else {
            $pyVersion = Get-NativeOutput $VenvPython @('-c', "import sys; print('%d.%d.%d' % sys.version_info[:3])")
            $imports = Get-NativeOutput $VenvPython @('-c', "import fastapi, uvicorn; print('ok')")
            if (-not $pyVersion) {
                Add-Problem 'backend\.venv is broken (its python.exe does not run; was Python uninstalled?)' @(
                    'delete the backend\.venv folder',
                    "then run: $Rerun -Install")
            } elseif ($imports -ne 'ok') {
                Add-Problem "backend packages are not installed in backend\.venv (Python $pyVersion)" @("$Rerun -Install")
            } else {
                Write-Ok "backend\.venv  Python $pyVersion, fastapi + uvicorn installed"
            }
        }

        Write-Step 'Checking the frontend packages (frontend\node_modules)'
        if (-not (Test-Path -LiteralPath $NodeModules) -and $Install -and $npmCmd -and (Test-Path -LiteralPath $PackageJson)) {
            Write-Step 'Installing the frontend packages (npm install)'
            Push-Location -LiteralPath $FrontendDir
            try {
                Invoke-Checked 'npm install' { & $npmCmd install }
            } finally {
                Pop-Location
            }
        }
        if (Test-Path -LiteralPath $NodeModules) {
            Write-Ok 'frontend\node_modules'
        } elseif (-not $Install) {
            Add-Problem 'frontend\node_modules not found' @("$Rerun -Install", 'or by hand: cd frontend; npm.cmd install')
        }

        Write-Step "Checking that ports $BackendPort and $FrontendPort are free"
        foreach ($port in @($BackendPort, $FrontendPort)) {
            if (Test-PortInUse $port) {
                Add-Problem "port $port is already in use (an earlier run still going, or another app)" @(
                    "find it: Get-NetTCPConnection -LocalPort $port -State Listen | Select-Object OwningProcess",
                    'then stop it: Stop-Process -Id <OwningProcess>')
            } else {
                Write-Ok "port $port is free"
            }
        }

        Write-Step 'Checking the API keys'
        $mockOn = $Mock -or ((Get-Setting $dotEnv 'DUBBING_MOCK' '0') -match '^(1|true|yes|on)$')
        if ($mockOn) { Write-Ok 'mock mode: no keys needed' } else {
            # Which keys the configured providers need (defaults from docs\API_CONTRACT.md).
            $needed = @{}
            if ((Get-Setting $dotEnv 'SEPARATION_PROVIDER' 'replicate') -eq 'replicate') { $needed['REPLICATE_API_TOKEN'] = $true }
            if ((Get-Setting $dotEnv 'STT_PROVIDER' 'elevenlabs') -eq 'elevenlabs') { $needed['ELEVENLABS_API_KEY'] = $true }
            if ((Get-Setting $dotEnv 'TRANSLATION_PROVIDER' 'anthropic') -eq 'anthropic') { $needed['ANTHROPIC_API_KEY'] = $true }
            if ((Get-Setting $dotEnv 'TTS_PROVIDER' 'elevenlabs') -eq 'elevenlabs') { $needed['ELEVENLABS_API_KEY'] = $true }
            if ((Get-Setting $dotEnv 'LIPSYNC_PROVIDER' 'replicate') -eq 'replicate') { $needed['REPLICATE_API_TOKEN'] = $true }
            $missingKeys = @($needed.Keys | Where-Object { -not (Get-Setting $dotEnv $_ '') } | Sort-Object)
            if ($missingKeys.Count -gt 0) {
                Write-Hint ("no value for {0} in backend\.env: jobs will fail with MISSING_API_KEY." -f ($missingKeys -join ', '))
                Write-Hint "add the keys to backend\.env, or try everything without keys: $Rerun -Mock"
            } else {
                Write-Ok 'keys for the configured providers are set'
            }
        }

        if ($script:Problems.Count -gt 0) {
            Write-Host ''
            Write-Host ("{0} problem(s) found; fix them as shown above and run the script again." -f $script:Problems.Count) -ForegroundColor Red
            $exitCode = 1
            break
        }
        if ($CheckOnly) {
            Write-Host ''
            Write-Host 'All checks passed. Run the script without -CheckOnly to start the app.' -ForegroundColor Green
            break
        }

        # ------------------------------------------------------------------------------- start
        $backendEnv = @{ PYTHONUNBUFFERED = '1'; PYTHONIOENCODING = 'utf-8' }
        if ($Mock) { $backendEnv['DUBBING_MOCK'] = '1' }
        Write-Step "Starting the backend: backend\.venv\Scripts\python.exe -m uvicorn app.main:app --port $BackendPort"
        $backend = Start-DevProcess -Name 'backend' -FilePath $VenvPython `
            -Arguments "-m uvicorn app.main:app --port $BackendPort" `
            -WorkingDirectory $BackendDir -Environment $backendEnv -GraceSec 5
        [void]$children.Add($backend)

        $frontendEnv = @{ NEXT_PUBLIC_API_URL = $ApiUrl; PORT = "$FrontendPort"; NEXT_TELEMETRY_DISABLED = '1'; BROWSER = 'none' }
        $comSpec = $env:ComSpec
        if (-not $comSpec) { $comSpec = Join-Path $env:SystemRoot 'System32\cmd.exe' }
        Write-Step "Starting the frontend: npm.cmd run dev (NEXT_PUBLIC_API_URL=$ApiUrl)"
        $frontend = Start-DevProcess -Name 'frontend' -FilePath $comSpec `
            -Arguments ('/d /s /c ""{0}" run dev"' -f $npmCmd) `
            -WorkingDirectory $FrontendDir -Environment $frontendEnv -GraceSec 0
        [void]$children.Add($frontend)

        Write-Step "Waiting for both to answer (up to $StartTimeoutSec s; the first Next.js compile takes a while)"
        $targets = @(
            [pscustomobject]@{
                Name = 'backend'; Url = $HealthUrl; MinStatus = 200; MaxStatus = 200; Ready = $false; Last = 'no answer yet'
                Hint = "Check the backend log above, or start it alone: cd backend; .\.venv\Scripts\python.exe -m uvicorn app.main:app --port $BackendPort"
            },
            [pscustomobject]@{
                Name = 'frontend'; Url = $FrontendUrl; MinStatus = 200; MaxStatus = 499; Ready = $false; Last = 'no answer yet'
                Hint = 'Check the Next.js log above, or start it alone: cd frontend; npm.cmd run dev'
            }
        )
        if (-not (Wait-ForServers -Children $children -Targets $targets -TimeoutSec $StartTimeoutSec)) {
            $exitCode = 1
            break
        }
        # Remember the whole process trees now, so nothing is left behind even if a parent
        # (cmd.exe, npm) exits before its children when stopping.
        foreach ($child in $children) {
            $child.Snapshot = @(Get-ProcessTree -RootId $child.Id -RootStartTime $child.StartTime)
        }

        Write-Host ''
        Write-Host "Ready: $FrontendUrl  (API: $ApiUrl, mock: $mockOn)" -ForegroundColor Green
        Write-Host 'Press Ctrl+C to stop both.' -ForegroundColor Green
        if (-not $NoBrowser) {
            try { Start-Process $FrontendUrl } catch { Write-Hint "could not open the browser; open $FrontendUrl yourself." }
        }

        :watch while ($true) {
            Start-Sleep -Milliseconds 500
            foreach ($child in $children) {
                if ($child.Process.HasExited) {
                    Write-Host ''
                    Write-Host ("The {0} stopped by itself (exit code {1}); see its log above. Stopping the other one." -f `
                        $child.Name, $child.Process.ExitCode) -ForegroundColor Red
                    $exitCode = 1
                    break watch
                }
            }
        }
    } while ($false)
    $interrupted = $false
} catch {
    $interrupted = $false
    Write-Host ''
    Write-Host "ERROR: $($_.Exception.Message)" -ForegroundColor Red
    $exitCode = 1
} finally {
    if ($children.Count -gt 0) { Stop-DevChildren -Children $children -Graceful $interrupted }
}
exit $exitCode
