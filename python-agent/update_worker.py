"""Allowlisted Python updates with checksum validation and rollback."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

ALLOWED = ('agent.py','platform_features.py','update_worker.py','service.py')


def version(value):
    import re
    if not re.fullmatch(r'\d+\.\d+\.\d+', str(value)):
        raise ValueError('Versão inválida.')
    return tuple(map(int,value.split('.')))


def validate_package(package, target_version, destination):
    with zipfile.ZipFile(package) as archive:
        names = archive.namelist()
        if len(names) != len(set(names)):
            raise ValueError('Arquivos duplicados no pacote.')
        if sum(item.file_size for item in archive.infolist()) > 50*1024*1024:
            raise ValueError('Pacote acima do limite permitido.')
        manifest = json.loads(archive.read('manifest.json'))
        if manifest.get('runtime') != 'python' or manifest.get('version') != target_version or manifest.get('schemaVersion') != 1:
            raise ValueError('Pacote não é uma atualização Python compatível.')
        entries = manifest.get('files',[])
        if sorted(entry.get('path','') for entry in entries) != sorted(ALLOWED):
            raise ValueError('Manifesto incompleto ou contém arquivos não permitidos.')
        platform_name = 'windows' if os.name == 'nt' else 'linux'
        if manifest.get('platform') not in (platform_name,'any'):
            raise ValueError('Pacote de outro sistema operacional.')
        for entry in entries:
            content = archive.read(entry['path'])
            if hashlib.sha256(content).hexdigest() != entry['sha256']:
                raise ValueError('Hash de arquivo inválido.')
            # Compile without executing untrusted contents.
            compile(content, entry['path'], 'exec')
            if entry['path'] == 'agent.py':
                tree = ast.parse(content)
                declared = [node.value.value for node in tree.body if isinstance(node,ast.Assign)
                            and any(isinstance(target,ast.Name) and target.id == 'VERSION' for target in node.targets)
                            and isinstance(node.value,ast.Constant)]
                if declared != [target_version]:
                    raise ValueError('Versão do código difere do manifesto.')
            (destination/entry['path']).write_bytes(content)
        return manifest


def prepare(job, config, root, current_version):
    payload = job.get('payload',{})
    if not config.get('updates',{}).get('enabled'):
        raise ValueError('Atualizações remotas desabilitadas nesta estação.')
    if version(payload.get('version','')) <= version(current_version):
        raise ValueError('Versão solicitada não é superior à instalada.')
    url = urllib.parse.urlparse(payload.get('downloadUrl',''))
    expected_host = urllib.parse.urlparse(config['supabaseUrl']).hostname
    github_path = f"/tpunisher2019-alt/ifms-labmonitor/releases/download/python-v{payload['version']}/IFMS-LabMonitor-Python-{'windows' if os.name=='nt' else 'linux'}-{payload['version']}.zip"
    github = url.netloc == 'github.com' and url.path == github_path and url.scheme == 'https'
    if not github and (url.scheme != 'https' or url.hostname != expected_host or not url.path.startswith('/storage/v1/object/sign/agent-releases/')):
        raise ValueError('Download deve vir do armazenamento privado autorizado.')
    if not config.get('updates',{}).get('allowChecksumOnly'):
        raise ValueError('Atualização exige autorização explícita para pacotes validados por SHA-256.')
    stage = Path(root)/('updates/'+uuid.uuid4().hex)
    stage.mkdir(parents=True)
    package = stage/'package.zip'
    request = urllib.request.Request(payload['downloadUrl'])
    with urllib.request.urlopen(request,timeout=120) as response, package.open('wb') as output:
        final = urllib.parse.urlparse(response.url)
        if final.scheme != 'https' or final.hostname not in (('github.com','release-assets.githubusercontent.com','objects.githubusercontent.com') if github else (expected_host,)):
            raise ValueError('Redirecionamento de download não autorizado.')
        count = 0
        while chunk := response.read(1024*1024):
            count += len(chunk)
            if count > 50*1024*1024:
                raise ValueError('Download acima do limite permitido.')
            output.write(chunk)
    if hashlib.sha256(package.read_bytes()).hexdigest() != payload.get('sha256','').lower():
        raise ValueError('SHA-256 do pacote não corresponde ao publicado.')
    validate_package(package,payload['version'],stage)
    descriptor = {'jobId':job['id'],'version':payload['version'],'stage':str(stage),'root':str(Path(__file__).resolve().parent)}
    task = stage/'task.json'
    task.write_text(json.dumps(descriptor),encoding='utf-8')
    command = [sys.executable,str(Path(__file__).resolve()),'--task',str(task)]
    if os.name == 'nt':
        with (stage/'worker.log').open('a') as log:
            subprocess.Popen(command,stdin=subprocess.DEVNULL,stdout=log,stderr=log,
                             creationflags=subprocess.CREATE_NO_WINDOW)
    else:
        subprocess.run(['systemd-run','--unit=labmonitor-python-update-'+uuid.uuid4().hex,
                        '--collect',*command],check=True,capture_output=True)


def control(action):
    if os.name == 'nt':
        import win32serviceutil
        import win32service
        if action == 'stop':
            win32serviceutil.StopService('IFMSLabMonitorPython')
            win32serviceutil.WaitForServiceStatus('IFMSLabMonitorPython',win32service.SERVICE_STOPPED,60)
        else:
            win32serviceutil.StartService('IFMSLabMonitorPython')
            win32serviceutil.WaitForServiceStatus('IFMSLabMonitorPython',win32service.SERVICE_RUNNING,30)
    else:
        subprocess.run(['systemctl',action,'labmonitor-python.service'],check=True)


def apply(task):
    root,stage = Path(task['root']).resolve(),Path(task['stage']).resolve()
    if not stage.is_relative_to(root/'data/updates'):
        raise ValueError('Caminho de atualização fora da instalação.')
    backup = stage/'backup'
    backup.mkdir()
    status,message = 'failed','Falha ao aplicar atualização.'
    stopped = False
    try:
        time.sleep(2)  # allow queue/handled marker to be committed before stopping
        control('stop')
        stopped = True
        for name in ALLOWED:
            shutil.copy2(root/name,backup/name)
        for name in ALLOWED:
            temporary = root/(name+'.new')
            shutil.copy2(stage/name,temporary)
            os.replace(temporary,root/name)
        marker = root/'data/running-version'
        marker.unlink(missing_ok=True)
        control('start')
        for _ in range(30):
            if marker.exists() and marker.read_text(encoding='ascii') == task['version']:
                break
            time.sleep(1)
        else:
            raise RuntimeError('Versão nova não confirmou inicialização.')
        time.sleep(5)
        if os.name == 'nt':
            import win32serviceutil
            import win32service
            if win32serviceutil.QueryServiceStatus('IFMSLabMonitorPython')[1] != win32service.SERVICE_RUNNING:
                raise RuntimeError('Agente atualizado não permaneceu ativo.')
        else:
            subprocess.run(['systemctl','is-active','--quiet','labmonitor-python.service'],check=True)
        status,message = 'succeeded','Atualização Python aplicada e agente reiniciado.'
    except Exception:
        if stopped:
            try:
                control('stop')
            except Exception:
                pass
            for name in ALLOWED:
                if (backup/name).exists():
                    shutil.copy2(backup/name,root/name)
            try:
                control('start')
            except Exception:
                pass
        message = 'Atualização falhou; restauração da versão anterior solicitada. Consulte worker.log.'
    from datetime import datetime,timezone
    result = dict(jobId=task['jobId'],targetVersion=task['version'],status=status,message=message,
                  timestampUtc=datetime.now(timezone.utc).isoformat())
    result_file = root/'data'/('update-result-'+uuid.uuid4().hex+'.json')
    temp = result_file.with_suffix('.tmp')
    temp.write_text(json.dumps(result),encoding='utf-8')
    os.replace(temp,result_file)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--task',required=True,type=Path)
    arguments = parser.parse_args()
    apply(json.loads(arguments.task.read_text(encoding='utf-8')))
