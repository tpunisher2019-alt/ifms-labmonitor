$ErrorActionPreference='Stop'
$target='C:\ProgramData\IFMS\LabMonitorPythonV1'
Stop-Service IFMSLabMonitorPython -ErrorAction SilentlyContinue
& (Join-Path $target '.venv/Scripts/python.exe') (Join-Path $target 'service.py') remove
if($LASTEXITCODE -ne 0){throw 'Falha ao remover serviço.'}
Write-Host 'Serviço removido. Arquivos, credenciais e fila local preservados.'
Write-Host 'O agente antigo não foi reativado automaticamente, para evitar duas versões conectadas.'
