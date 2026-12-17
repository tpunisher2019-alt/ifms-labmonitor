param([ValidateSet('windows','linux')][string]$Platform='windows')
$ErrorActionPreference='Stop'
$project=Split-Path $PSScriptRoot -Parent
$resources=Join-Path $project 'outputs/python-resources'
$output=Join-Path $project 'outputs'
$stage=Join-Path ([IO.Path]::GetTempPath()) ('lm-python-release-'+[Guid]::NewGuid().ToString('N'))
$version = (Select-String -Path (Join-Path $project 'python-agent/agent.py') -Pattern "^VERSION = '([0-9.]+)'").Matches[0].Groups[1].Value
if (-not $version) { throw 'Version missing' }
try {
    New-Item -ItemType Directory -Path $stage -Force | Out-Null
    $core=@('agent.py','platform_features.py','update_worker.py','service.py')
    $files=$core+@('config.json','requirements.txt','README.md')
    if ($Platform -eq 'windows') { $files+=@('install.bat','install-windows.bat','install-windows.ps1','uninstall-windows.ps1') }
    else { $files+=@('install.sh','install-linux.sh','labmonitor-python.service','uninstall.sh') }
    foreach ($name in $files) { Copy-Item -LiteralPath (Join-Path $project "python-agent/$name") -Destination (Join-Path $stage $name) }
    Copy-Item -LiteralPath (Join-Path $project 'config/policy.json') -Destination (Join-Path $stage 'policy.json')
    $entries=@($core | ForEach-Object { @{path=$_;sha256=(Get-FileHash -LiteralPath (Join-Path $stage $_)).Hash.ToLowerInvariant()} })
    $manifest=@{schemaVersion=1;version=$version;runtime='python';platform=$Platform;files=$entries}
    [IO.File]::WriteAllText((Join-Path $stage 'manifest.json'),($manifest|ConvertTo-Json -Depth 6),(New-Object Text.UTF8Encoding($false)))
    New-Item -ItemType Directory -Path (Join-Path $stage 'wheels') -Force | Out-Null
    $wheelFilter=if($Platform -eq 'windows'){'*win_amd64.whl'}else{'*manylinux*.whl'}
    $wheels=@(Get-ChildItem -LiteralPath (Join-Path $resources 'wheels') -Filter $wheelFilter -File)
    if(-not $wheels.Count){throw 'Dependências locais ausentes; prepare outputs/python-resources/wheels.'}
    foreach($wheel in $wheels){Copy-Item -LiteralPath $wheel.FullName -Destination (Join-Path $stage 'wheels')}
    if($Platform -eq 'windows') {
        $runtime=Join-Path $resources 'python-setup.exe'
        $signature=Get-AuthenticodeSignature -LiteralPath $runtime
        if($signature.Status -ne 'Valid' -or $signature.SignerCertificate.Subject -notmatch 'Python Software Foundation'){throw 'Runtime Python sem assinatura válida.'}
        Copy-Item -LiteralPath $runtime -Destination (Join-Path $stage 'python-setup.exe')
    }
    New-Item -ItemType Directory -Path $output -Force | Out-Null
    $zip=Join-Path $output "IFMS-LabMonitor-Python-$Platform-$version.zip"
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if(Test-Path -LiteralPath $zip){ throw 'Release already built' }
    [IO.Compression.ZipFile]::CreateFromDirectory($stage,$zip)
    Get-FileHash -LiteralPath $zip
} finally {
    $resolved=[IO.Path]::GetFullPath($stage)
    if($resolved.StartsWith([IO.Path]::GetTempPath()) -and (Split-Path $resolved -Leaf) -like 'lm-python-release-*'){Remove-Item -LiteralPath $resolved -Recurse -Force}
}
