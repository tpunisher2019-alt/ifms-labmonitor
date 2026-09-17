"""Native platform integrations. No keyboard, screen or wallpaper image capture."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time


def session_id(pid):
    if os.name == 'nt':
        import win32ts
        return win32ts.ProcessIdToSessionId(pid)
    try:
        # audit login session is stable across processes in the same login.
        value = Path('/proc', str(pid), 'sessionid').read_text().strip()
        return int(value) if value != '4294967295' else os.getsid(pid)
    except (OSError, ValueError):
        return 0


def wallpaper_snapshots():
    import psutil
    snapshots, seen = [], set()
    for process in psutil.process_iter(['pid', 'name', 'username', 'create_time']):
        try:
            info = process.info
            expected = 'explorer.exe' if os.name == 'nt' else 'gnome-shell'
            if info['name'].casefold() != expected:
                continue
            user = info['username']
            sid = session_id(info['pid'])
            if not user or (user, sid) in seen:
                continue
            if os.name == 'nt':
                import win32security
                import winreg
                account = win32security.ConvertSidToStringSid(win32security.LookupAccountName(None, user)[0])
                with winreg.OpenKey(winreg.HKEY_USERS, account + r'\Control Panel\Desktop') as key:
                    path = str(winreg.QueryValueEx(key, 'Wallpaper')[0]).strip().lower()
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r'SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList' + '\\' + account) as key:
                    profile = os.path.expandvars(winreg.QueryValueEx(key, 'ProfileImagePath')[0])
                image = Path(profile, 'AppData/Roaming/Microsoft/Windows/Themes/TranscodedWallpaper')
                stat = image.stat() if image.exists() else None
                # Same .NET UTC ticks used by the existing PowerShell agent.
                ticks = stat.st_mtime_ns // 100 + 621355968000000000 if stat else 0
                canonical = f'{path}|{stat.st_size if stat else 0}|{ticks}'
            else:
                import pwd
                account = pwd.getpwnam(user)
                environment = dict(os.environ, HOME=account.pw_dir,
                                   XDG_RUNTIME_DIR=f'/run/user/{account.pw_uid}',
                                   DBUS_SESSION_BUS_ADDRESS=f'unix:path=/run/user/{account.pw_uid}/bus')
                if not Path(environment['XDG_RUNTIME_DIR'], 'bus').exists():
                    continue
                values = []
                for setting in ('picture-uri', 'picture-uri-dark', 'picture-options'):
                    result = subprocess.run(['runuser','-u',user,'--','gsettings','get',
                                             'org.gnome.desktop.background',setting],
                                            env=environment, capture_output=True, text=True, timeout=5)
                    if result.returncode == 0:
                        values.append(result.stdout.strip())
                if not values:
                    continue
                canonical = '|'.join(values)
            seen.add((user, sid))
            snapshots.append({'user':user,'sessionId':sid,
                              'fingerprint':hashlib.sha256(canonical.encode()).hexdigest()})
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError, ValueError, subprocess.TimeoutExpired):
            continue
        except Exception:
            # Registry/COM may be unavailable during user logoff; try next poll.
            continue
    return snapshots


def rename_windows(name):
    import win32com.client
    import win32api
    systems = list(win32com.client.GetObject('winmgmts:root/cimv2').ExecQuery('select * from Win32_ComputerSystem'))
    if not systems or systems[0].PartOfDomain:
        raise RuntimeError('Máquina no domínio: renomeação exige autorização do domínio.')
    win32api.SetComputerNameEx(5, name)  # ComputerNamePhysicalDnsHostname


def schedule_restart():
    if os.name == 'nt':
        subprocess.run([str(Path(os.environ['SystemRoot'],'System32/shutdown.exe')),
                        '/r','/t','60','/c','IFMS LabMonitor: aplicando nome definido pelo administrador. Salve seu trabalho.'], check=True)
    else:
        raise RuntimeError('Renomeação Linux não faz parte do protocolo atual do servidor.')


def apply_name(store, assignment, metadata, timestamp):
    if not assignment:
        return False
    name = str(assignment.get('desired_hostname','')).upper()
    if not re.fullmatch(r'(?=.{1,15}$)(?![0-9]+$)[A-Z0-9](?:[A-Z0-9-]*[A-Z0-9])?', name):
        raise ValueError('Nome remoto inválido.')
    bound = assignment.get('bound_mac') or assignment.get('mac')
    if assignment.get('mac') != metadata.get('activeMac') or bound not in metadata.get('macAddresses',[]):
        return False
    previous = store.get('name_assignment', {})
    if metadata['hostname'].upper() == name or previous.get('revision') == assignment['revision']:
        return False
    result = dict(revision=assignment['revision'], mac=bound, desiredHostname=name,
                  status='failed', message='', timestampUtc=timestamp)
    try:
        if os.name != 'nt':
            raise RuntimeError('Renomeação disponível somente para Windows no servidor atual.')
        rename_windows(name)
        result.update(status='reboot_pending', message='Nome aplicado; reinicialização em 60 segundos.')
        store.set('name_assignment', result)
        # Persist report BEFORE scheduling reboot. Send it in the next immediate sync.
        schedule_restart()
    except Exception as error:
        result.update(status='failed', message=str(error)[:500])
    store.set('name_assignment', result)
    store.queue('name_result', result)
    return True


def migrate_legacy(store, root, metadata):
    """Preserve source files and event IDs; transactional, repeat-safe import."""
    root = Path(root).resolve()
    marker = 'legacy_import:' + str(root)
    if store.get(marker):
        return
    identity_path = root / 'data/state/device-identity.json'
    identity = json.loads(identity_path.read_text(encoding='utf-8-sig')) if identity_path.exists() else None
    if identity and (not identity.get('deviceId') or not identity.get('deviceSecret')):
        raise ValueError('Credencial antiga incompleta; migração interrompida.')
    items = []
    for file in sorted((root/'data/outbox').glob('*.json')):
        item = json.loads(file.read_text(encoding='utf-8-sig'))
        if item.get('kind') in ('event','job_result','name_result'):
            items.append(item)
    if len(items) > 10000:
        raise ValueError('Fila antiga acima do limite; sincronize antes de migrar.')
    # One transaction prevents duplicate import on power loss.
    snapshot_path = root/'data/state/inventory.json'
    pending_snapshot = None
    if (root/'data/state/inventory-pending.flag').exists() and snapshot_path.exists():
        pending_snapshot = json.loads(snapshot_path.read_text(encoding='utf-8-sig'))
    with store.db:
        if identity and not store.get('identity'):
            store.db.execute('insert or replace into state values(?,?)',('identity',json.dumps(identity)))
            store.db.execute('insert or replace into state values(?,?)',('identity_hardware',json.dumps(metadata['hardwareFingerprint'])))
        for item in items:
            store.db.execute('insert into outbox(value) values(?)',(json.dumps(item),))
        if pending_snapshot:
            store.db.execute('insert or replace into state values(?,?)',('pending_inventory',json.dumps(pending_snapshot)))
        store.db.execute('insert or replace into state values(?,?)',(marker,'true'))
