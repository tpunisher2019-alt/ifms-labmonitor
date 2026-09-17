import json
import io
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from unittest.mock import MagicMock
import agent
import hashlib
import zipfile
import platform_features as features
import update_worker


class PilotTests(unittest.TestCase):
    def test_names_and_path_rules(self):
        rule = {'enabled':True,'match':{'processNames':['Minecraft.exe']}}
        self.assertTrue(agent.match_rule({'name':'MINECRAFT.EXE'}, rule))
        self.assertFalse(agent.match_rule({'name':'notepad.exe'}, rule))
        rule['enabled'] = False
        self.assertFalse(agent.match_rule({'name':'Minecraft.exe'}, rule))

    def test_queue_survives_restart_and_partial_ack(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            agent.queue_event(store, 'ProhibitedApplicationDetected', 'student', {})
            agent.queue_event(store, 'WallpaperChanged', 'student', {})
            first = store.batch()[0][0]
            store.db.close()
            store = agent.Store(root)
            self.assertEqual(len(store.batch()),2)
            store.acknowledge([first])
            self.assertEqual(len(store.batch()),1)
            store.db.close()

    def test_failed_or_mismatched_sync_never_drops_queue(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            store.set('identity', {'deviceId':'test','deviceSecret':'test'})
            agent.queue_event(store, 'ProhibitedApplicationDetected', 'student', {})
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            with patch.object(client,'post',return_value={'accepted':False,'reEnrollmentRequired':True}):
                with self.assertRaises(RuntimeError):
                    client.sync(store,{})
            self.assertEqual(len(store.batch()),1)
            store.db.close()

    def test_ack_and_unsupported_remote_update(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            store.set('identity', {'deviceId':'test','deviceSecret':'test'})
            agent.queue_event(store, 'ProhibitedApplicationDetected', 'student', {})
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            response = {'accepted':True,'jobs':[{'id':'job','type':'agent_update'}]}
            with patch.object(client,'post',return_value=response):
                client.sync(store,{})
                client.sync(store,{})
            self.assertEqual(store.get('handled_jobs'),['job'])
            store.db.close()

    def test_enrollment_is_opt_in(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            with patch.object(client,'post') as request:
                with self.assertRaises(RuntimeError):
                    client.sync(store,{})
                request.assert_not_called()
            store.db.close()

    def test_configuration_connected(self):
        config = json.loads((Path(__file__).parent/'config.json').read_text())
        self.assertTrue(config['enabled'])
        self.assertTrue(config['allowEnrollment'])
        self.assertGreaterEqual(config['syncIntervalSeconds'],1200)
        self.assertNotIn('deviceSecret', config)
        self.assertNotIn('service_role', config)

    def test_process_events_deduplicated_and_stopped(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            process = SimpleNamespace(info={'pid':123,'name':'minecraft.exe','exe':'','username':'student','create_time':1})
            policy = {'rules':[{'id':'game','displayName':'Minecraft','enabled':True,'match':{'processNames':['minecraft.exe']}}]}
            with patch('psutil.process_iter', return_value=[process]), patch('platform_features.session_id',return_value=1):
                agent.scan_processes(store, policy)
                agent.scan_processes(store, policy)
            self.assertEqual(len(store.batch()),1)
            with patch('psutil.process_iter', return_value=[]):
                agent.scan_processes(store, policy)
            self.assertEqual([item['payload']['type'] for _,item in store.batch()],
                             ['ProhibitedApplicationDetected','ProhibitedApplicationStopped'])
            store.db.close()

    def test_inventory_only_when_requested(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            store.set('identity', {'deviceId':'test','deviceSecret':'test'})
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            with patch('agent.inventory',return_value={'software':[]}) as collect:
                with patch.object(client,'post',return_value={'accepted':True,'jobs':[]}):
                    client.sync(store,{})
                collect.assert_not_called()
                with patch.object(client,'post',return_value={'accepted':True,'jobs':[{'id':'inv','type':'inventory_refresh'}]}):
                    client.sync(store,{})
                collect.assert_called_once()
                self.assertEqual(store.get('pending_inventory'),{'software':[]})
            store.db.close()

    def test_wallpaper_initial_baseline_and_change_only(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            snap = {'user':'student','sessionId':7,'fingerprint':'first'}
            with patch('platform_features.wallpaper_snapshots',return_value=[snap]):
                agent.scan_wallpapers(store)
                agent.scan_wallpapers(store)
            self.assertFalse(store.batch())
            with patch('platform_features.wallpaper_snapshots',return_value=[dict(snap,fingerprint='second')]):
                agent.scan_wallpapers(store)
            event = store.batch()[0][1]['payload']
            self.assertEqual(event['type'],'WallpaperChanged')
            self.assertEqual(event['sessionId'],7)
            self.assertFalse(event['data']['imageStored'])
            store.db.close()

    def test_hardware_mismatch_never_contacts_server(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            store.set('identity',{'deviceId':'id','deviceSecret':'secret'})
            store.set('identity_hardware','old')
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            with patch.object(client,'post') as request:
                with self.assertRaises(RuntimeError):
                    client.sync(store,{'hardwareFingerprint':'new'})
                request.assert_not_called()
            store.db.close()

    def test_name_mac_validation_and_revision_dedup(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            metadata = {'activeMac':'A','macAddresses':['A'],'hostname':'OLD'}
            assignment = {'mac':'A','bound_mac':'A','desired_hostname':'TL-LAB04-09','revision':'r1'}
            with patch('platform_features.os.name','nt'),patch('platform_features.rename_windows') as rename,patch('platform_features.schedule_restart') as reboot:
                self.assertFalse(features.apply_name(store,dict(assignment,mac='B'),metadata,agent.now()))
                self.assertTrue(features.apply_name(store,assignment,metadata,agent.now()))
                self.assertFalse(features.apply_name(store,assignment,metadata,agent.now()))
                rename.assert_called_once_with('TL-LAB04-09')
                reboot.assert_called_once()
            self.assertEqual(store.batch()[0][1]['kind'],'name_result')
            store.db.close()

    def test_invalid_name_never_executes(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            with patch('platform_features.rename_windows') as rename:
                with self.assertRaises(ValueError):
                    features.apply_name(store,{'desired_hostname':'bad;command'}, {},agent.now())
                rename.assert_not_called()
            store.db.close()

    def test_inventory_followup_is_requested(self):
        with tempfile.TemporaryDirectory() as root:
            store = agent.Store(root)
            store.set('identity', {'deviceId':'test','deviceSecret':'test'})
            client = agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync'})
            with patch.object(client,'post',return_value={'accepted':True,'jobs':[{'id':'inv','type':'inventory_refresh'}]}),patch('agent.inventory',return_value={'software':[]}):
                self.assertTrue(client.sync(store,{}))
            store.db.close()

    def test_update_refuses_downgrade_and_external_download(self):
        config = {'supabaseUrl':'https://test.supabase.co','updates':{'enabled':True,'allowChecksumOnly':True}}
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaises(ValueError):
                update_worker.prepare({'id':'job','payload':{'version':'2.3.4'}},config,root,'3.0.0')
            with self.assertRaises(ValueError):
                update_worker.prepare({'id':'job','payload':{'version':'3.0.1','downloadUrl':'https://evil.example/file.zip'}},config,root,'3.0.0')

    def test_update_allowlist_hash_and_runtime(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            contents={name:(b"VERSION = '3.0.1'\n" if name == 'agent.py' else b'pass\n') for name in update_worker.ALLOWED}
            files = [{'path':name,'sha256':hashlib.sha256(contents[name]).hexdigest()} for name in update_worker.ALLOWED]
            manifest = {'schemaVersion':1,'runtime':'python','version':'3.0.1','platform':'any','files':files}
            package = directory/'test.zip'
            def build(value):
                with zipfile.ZipFile(package,'w') as archive:
                    archive.writestr('manifest.json',json.dumps(value))
                    for name in update_worker.ALLOWED:
                        archive.writestr(name,contents[name])
            build(manifest)
            destination = directory/'stage'
            destination.mkdir()
            update_worker.validate_package(package,'3.0.1',destination)
            self.assertTrue((destination/'agent.py').exists())
            build(dict(manifest,runtime='powershell'))
            with self.assertRaises(ValueError):
                update_worker.validate_package(package,'3.0.1',destination)
            files[0]['sha256']='0'*64
            build(manifest)
            with self.assertRaises(ValueError):
                update_worker.validate_package(package,'3.0.1',destination)

    def test_legacy_import_preserves_source_and_is_repeat_safe(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root)
            legacy = directory/'legacy'
            (legacy/'data/state').mkdir(parents=True)
            (legacy/'data/outbox').mkdir()
            (legacy/'data/state/device-identity.json').write_text(json.dumps({'deviceId':'id','deviceSecret':'secret'}))
            original = legacy/'data/outbox/item.json'
            original.write_text(json.dumps({'kind':'event','payload':{'eventId':'original'}}))
            store = agent.Store(directory/'new')
            features.migrate_legacy(store,legacy,{'hardwareFingerprint':'hardware'})
            features.migrate_legacy(store,legacy,{'hardwareFingerprint':'hardware'})
            self.assertEqual(len(store.batch()),1)
            self.assertEqual(store.batch()[0][1]['payload']['eventId'],'original')
            self.assertTrue(original.exists())
            store.db.close()

    def test_wire_protocol_uses_device_secret_not_admin_key(self):
        client=agent.Client({'supabaseUrl':'https://test.supabase.co','edgeFunctionName':'device-sync','publishableKey':'public'})
        context=MagicMock()
        context.__enter__.return_value=io.BytesIO(b'{"accepted":true}')
        with patch('urllib.request.urlopen',return_value=context) as send:
            self.assertTrue(client.post({'action':'sync'},{'deviceId':'device','deviceSecret':'own-secret'})['accepted'])
        request=send.call_args.args[0]
        self.assertEqual(request.get_header('Authorization'),'Bearer own-secret')
        self.assertEqual(request.get_header('Apikey'),'public')
        self.assertEqual(request.get_header('X-device-id'),'device')
        self.assertEqual(json.loads(request.data),{'action':'sync'})


if __name__ == '__main__':
    unittest.main()
