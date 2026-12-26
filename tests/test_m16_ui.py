"""M16 UI, version inventory, update check and dashboard endpoint tests."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from urllib import error as urlerror

import dsh_mcp
from dsh_mcp import dashboard, dashboard_ui, panel, panel_ui, runtime_config, sessions, updates, version_info
from dsh_mcp.policy import Policy

ROOT = Path(__file__).resolve().parents[1]


def segment(text, start, end):
    begin = text.index(start)
    finish = text.index(end, begin + len(start))
    return text[begin:finish]


class VersionInfoCollectionTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()

    def test_source_checkout_exposes_full_inventory(self):
        checkout = self.root / 'checkout'
        module_dir = checkout / 'dsh_mcp'
        module_dir.mkdir(parents=True)
        (checkout / 'pyproject.toml').write_text('[project]' + chr(10) + 'name = "dsh-mcp"' + chr(10), encoding='utf8')
        info = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(info['bridge_version'], dsh_mcp.__version__)
        self.assertEqual(info['plugin_version'], dsh_mcp.PLUGIN_VERSION)
        self.assertIsNone(info['package_version'])
        self.assertIsNone(info['bundle_version'])
        self.assertIsNone(info['cli_version'])
        self.assertEqual(info['protocol_version'], '2026-01-26')
        self.assertEqual(info['protocol_label'], 'MCP Apps 2026-01-26')
        self.assertEqual(info['db_schema_version'], sessions.SCHEMA_VERSION)
        self.assertEqual(info['install_mode'], 'source')
        self.assertEqual(info['upgrade_command'], 'git pull; python -m pip install -U -e .')
        self.assertEqual(info['release_url'], version_info.RELEASE_URL)
        self.assertFalse(info['plugin_version_mismatch'])
        self.assertEqual(info['plugin_version_mismatch_reason'], '')

    def test_plugin_bundle_copy_without_dist_info_and_mismatch(self):
        plugin = self.root / 'plugin'
        module_dir = plugin / 'dsh_mcp'
        module_dir.mkdir(parents=True)
        bundle = plugin / 'bundle_version.json'
        bundle.write_text(json.dumps({'dsh_mcp_version': dsh_mcp.__version__,
                                      'plugin_version': dsh_mcp.PLUGIN_VERSION}), encoding='utf8')
        info = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(info['install_mode'], 'plugin_bundle')
        self.assertIsNone(info['package_version'])
        self.assertEqual(info['bundle_version'], dsh_mcp.__version__)
        self.assertEqual(info['plugin_version'], dsh_mcp.PLUGIN_VERSION)
        self.assertFalse(info['plugin_version_mismatch'])
        self.assertIn('m0_package.py', info['upgrade_command'])
        self.assertIn(str(plugin), info['upgrade_command'])
        self.assertTrue(info['upgrade_command'].endswith('--upgrade'))

        bundle.write_text(json.dumps({'dsh_mcp_version': '0.0.1', 'plugin_version': '0.0.2'}), encoding='utf8')
        mismatch = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertTrue(mismatch['plugin_version_mismatch'])
        self.assertIn('0.0.1', mismatch['plugin_version_mismatch_reason'])
        self.assertIn('0.0.2', mismatch['plugin_version_mismatch_reason'])
        summary = version_info.summary(mismatch)
        self.assertTrue(summary['plugin_version_mismatch'])
        self.assertIn('0.0.1', summary['plugin_version_mismatch_reason'])
        self.assertEqual(set(summary), {'bridge_version', 'plugin_version', 'cli_version',
                                        'db_schema_version', 'plugin_version_mismatch',
                                        'plugin_version_mismatch_reason'})

        bundle.write_text('{broken json', encoding='utf8')
        unreadable = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertTrue(unreadable['plugin_version_mismatch'])
        self.assertIn('unreadable', unreadable['plugin_version_mismatch_reason'].lower())

        copied = self.root / 'copied' / 'dsh_mcp'
        copied.mkdir(parents=True)
        mode = version_info.collect_version_info(module_dir=copied, environ={'DSH_MCP_PLUGIN_MODE': '1'})
        self.assertEqual(mode['install_mode'], 'plugin_bundle')
        self.assertIn('m0_package.py', mode['upgrade_command'])
        self.assertIn('USERPROFILE', mode['upgrade_command'])
        self.assertIn('dsh-delegate', mode['upgrade_command'])

    def test_wheel_editable_metadata_and_cli_version(self):
        site = self.root / 'site-packages'
        module_dir = site / 'dsh_mcp'
        module_dir.mkdir(parents=True)
        dist = site / 'dsh_mcp-2.1.5.dist-info'
        dist.mkdir()
        (dist / 'METADATA').write_text('Metadata-Version: 2.1' + chr(10) + 'Name: dsh-mcp' + chr(10)
                                       + 'Version: 2.1.5' + chr(10), encoding='utf8')
        wheel = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(wheel['install_mode'], 'wheel')
        self.assertEqual(wheel['package_version'], '2.1.5')
        self.assertEqual(wheel['upgrade_command'], 'python -m pip install -U --force-reinstall dsh-mcp')
        (dist / 'METADATA').unlink()
        fallback = version_info.collect_version_info(module_dir=module_dir, environ={})
        self.assertEqual(fallback['package_version'], '2.1.5')
        override = version_info.collect_version_info(module_dir=module_dir, package_version='9.9.9',
                                                    environ={})
        self.assertEqual(override['package_version'], '9.9.9')

        editable_root = self.root / 'editable'
        editable_module = editable_root / 'dsh_mcp'
        editable_module.mkdir(parents=True)
        (editable_root / 'pyproject.toml').write_text('[project]' + chr(10) + 'name = "dsh-mcp"' + chr(10),
                                                      encoding='utf8')
        editable_dist = editable_root / 'dsh_mcp-2.1.5.dist-info'
        editable_dist.mkdir()
        (editable_dist / 'METADATA').write_text('Name: dsh-mcp' + chr(10) + 'Version: 2.1.5' + chr(10),
                                                encoding='utf8')
        (editable_dist / 'direct_url.json').write_text(json.dumps({'url': 'file:///repo',
            'dir_info': {'editable': True}}), encoding='utf8')
        editable = version_info.collect_version_info(module_dir=editable_module, environ={})
        self.assertEqual(editable['install_mode'], 'editable')
        self.assertEqual(editable['upgrade_command'], 'python -m pip install -U -e .')

        app_root = self.root / 'dsh-app'
        pkg = app_root / 'resources' / 'app' / 'dsh' / 'node_modules' / '@deepseek-ai' / 'dsh'
        (pkg / 'lib').mkdir(parents=True)
        cli = pkg / 'lib' / 'bin.js'
        cli.write_text('', encoding='utf8')
        (pkg / 'package.json').write_text(json.dumps({'name': '@deepseek-ai/dsh', 'version': '3.4.5'}),
                                          encoding='utf8')
        by_env = version_info.collect_version_info(module_dir=module_dir,
                                                   environ={'DSH_MCP_CLI_JS': str(cli)})
        self.assertEqual(by_env['cli_version'], '3.4.5')
        by_root = version_info.collect_version_info(module_dir=module_dir,
                                                    environ={'DSH_MCP_ROOT': str(app_root)})
        self.assertEqual(by_root['cli_version'], '3.4.5')
        explicit = version_info.collect_version_info(module_dir=module_dir, cli=cli, environ={})
        self.assertEqual(explicit['cli_version'], '3.4.5')


class UpdateSemverAndCheckTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / 'home'
        (self.home / 'mcp-bridge-dev').mkdir(parents=True)
        self.cache = self.home / 'mcp-bridge-dev' / updates.CACHE_FILENAME
        self.runtime_cfg = self.home / runtime_config.FILENAME
        self.runtime_cfg.write_text('{"permission_mode": "read-only"}' + chr(10), encoding='utf8')
        self.runtime_original = self.runtime_cfg.read_bytes()
        self.releases = [
            {'tag_name': 'v2.1.0rc10', 'prerelease': True, 'draft': False,
             'published_at': '2026-01-01T00:00:00Z',
             'html_url': 'https://github.com/xfx262866551/dsh-mcp/releases/tag/v2.1.0rc10',
             'body': 'N' * 2000},
            {'tag_name': 'v2.1.0rc9', 'prerelease': True, 'draft': False, 'body': 'old'},
            {'tag_name': 'v2.0.0', 'prerelease': False, 'draft': False, 'body': 'stable'},
        ]

    def assert_runtime_config_untouched(self):
        self.assertEqual(self.runtime_cfg.read_bytes(), self.runtime_original)
        self.assertNotEqual(self.cache, self.runtime_cfg)
        self.assertNotEqual(updates.CACHE_FILENAME, runtime_config.FILENAME)

    def test_parse_version_prerelease_rc_ordering(self):
        rc9 = updates.parse_version('2.1.0rc9')
        rc10 = updates.parse_version('v2.1.0rc10')
        final = updates.parse_version(' 2.1.0 ')
        self.assertLess(updates.parse_version('2.0.9'), rc9)
        self.assertLess(rc9, rc10)
        self.assertLess(rc10, final)
        self.assertEqual(updates.parse_version('V2.1.0'), final)
        self.assertLess(updates.parse_version('2.1.0a1'), updates.parse_version('2.1.0b1'))
        self.assertLess(updates.parse_version('2.1.0b1'), updates.parse_version('2.1.0rc1'))
        self.assertLess(final, updates.parse_version('2.1.0.post1'))
        self.assertLess(updates.parse_version('2.1.0.dev1'), updates.parse_version('2.1.0a1'))
        for bad in ('', 'not-a-version', '2.1', None, 210):
            with self.assertRaises(ValueError):
                updates.parse_version(bad)
        source = (ROOT / 'dsh_mcp' / 'updates.py').read_text(encoding='utf8')
        self.assertNotIn('import packaging', source)
        self.assertNotIn('from packaging', source)

    def test_update_available_writes_independent_cache_file(self):
        calls = []
        def fetcher(url, timeout):
            calls.append((url, timeout))
            return self.releases
        result = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=fetcher)
        self.assertEqual(result['status'], 'update_available')
        self.assertEqual(result['current_version'], '2.1.0rc9')
        self.assertEqual(result['latest_version'], '2.1.0rc10')
        self.assertTrue(result['is_prerelease'])
        self.assertFalse(result['cached'])
        self.assertGreater(result['checked_at'], 0)
        self.assertLessEqual(len(result['changelog_summary']), updates.MAX_CHANGELOG)
        self.assertTrue(result['upgrade_command'])
        self.assertIn('在途任务', result['warning'])
        self.assertEqual(calls, [('https://api.github.com/repos/xfx262866551/dsh-mcp/releases?per_page=10',
                                 updates.TIMEOUT)])
        self.assertTrue(self.cache.is_file())
        data = json.loads(self.cache.read_text(encoding='utf8'))
        self.assertEqual(data['repo'], updates.DEFAULT_REPO)
        self.assertEqual(data['latest_version'], '2.1.0rc10')
        self.assertIsInstance(data['checked_at'], (int, float))
        self.assertTrue(data['include_prerelease'])
        self.assert_runtime_config_untouched()
        self.assertEqual(sorted(p.name for p in self.home.iterdir()),
                         sorted(['mcp-bridge-dev', runtime_config.FILENAME]))

    def test_up_to_date_and_channel_filtering(self):
        same = updates.check_for_updates('2.1.0', self.cache,
                                         fetcher=lambda url: [{'tag_name': 'v2.1.0', 'body': 'notes'}],
                                         force=True)
        self.assertEqual(same['status'], 'up_to_date')
        self.assertEqual(same['latest_version'], '2.1.0')
        self.assertFalse(same['cached'])
        latest_rc = updates.check_for_updates('2.1.0rc10', self.root / 'rc.json',
                                              fetcher=lambda url: self.releases, force=True)
        self.assertEqual(latest_rc['status'], 'up_to_date')
        self.assertEqual(latest_rc['latest_version'], '2.1.0rc10')
        stable_only = updates.check_for_updates('2.1.0rc10', self.root / 'stable.json',
                                                fetcher=lambda url: self.releases,
                                                include_prerelease=False, force=True)
        self.assertEqual(stable_only['status'], 'up_to_date')
        self.assertEqual(stable_only['latest_version'], '2.0.0')
        self.assertFalse(stable_only['is_prerelease'])

    def test_offline_rate_limited_and_cache_fallback(self):
        def offline(url, timeout=5):
            raise urlerror.URLError('offline')
        offline_result = updates.check_for_updates('2.1.0', self.root / 'off.json',
                                                   fetcher=offline, force=True)
        self.assertEqual(offline_result['status'], 'offline')
        self.assertFalse(offline_result['cached'])
        self.assertIsNone(offline_result['latest_version'])
        self.assertIn('GitHub', offline_result['message'])
        self.assertFalse((self.root / 'off.json').exists())

        def http_429(url, timeout=5):
            raise urlerror.HTTPError(url, 429, 'rate', {}, None)
        limited = updates.check_for_updates('2.1.0', self.root / 'rl1.json',
                                             fetcher=http_429, force=True)
        self.assertEqual(limited['status'], 'rate_limited')
        self.assertIn('限流', limited['message'])
        limited_tuple = updates.check_for_updates('2.1.0', self.root / 'rl2.json',
                                                  fetcher=lambda url: (403, '{}'), force=True)
        self.assertEqual(limited_tuple['status'], 'rate_limited')
        limited_dict = updates.check_for_updates('2.1.0', self.root / 'rl3.json',
                                                 fetcher=lambda url: {'message': 'API rate limit exceeded'},
                                                 force=True)
        self.assertEqual(limited_dict['status'], 'rate_limited')
        errored = updates.check_for_updates('2.1.0', self.root / 'err.json',
                                            fetcher=lambda url: object(), force=True)
        self.assertEqual(errored['status'], 'error')
        self.assertIn('检查更新失败', errored['message'])
        self.assert_runtime_config_untouched()

        updates.check_for_updates('2.1.0rc9', self.cache, fetcher=lambda url: self.releases)
        data = json.loads(self.cache.read_text(encoding='utf8'))
        data['checked_at'] = time.time() - updates.DEFAULT_TTL - 10
        self.cache.write_text(json.dumps(data), encoding='utf8')
        stale = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=offline, force=True)
        self.assertEqual(stale['status'], 'offline')
        self.assertTrue(stale['cached'])
        self.assertEqual(stale['latest_version'], '2.1.0rc10')
        self.assertIn('上次缓存', stale['warning'])
        self.assertTrue(self.cache.is_file())
        self.assert_runtime_config_untouched()

    def test_cache_ttl_hit_and_force_refresh(self):
        count = {'n': 0}
        def counting(url, timeout=5):
            count['n'] += 1
            return self.releases
        first = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=counting)
        self.assertFalse(first['cached'])
        self.assertEqual(count['n'], 1)
        data = json.loads(self.cache.read_text(encoding='utf8'))
        data['checked_at'] = time.time() - 100
        self.cache.write_text(json.dumps(data), encoding='utf8')
        hit = updates.check_for_updates('2.1.0rc9', self.cache,
                                        fetcher=lambda url: (_ for _ in ()).throw(AssertionError('network used')))
        self.assertTrue(hit['cached'])
        self.assertEqual(hit['status'], 'update_available')
        self.assertEqual(hit['latest_version'], '2.1.0rc10')
        self.assertEqual(count['n'], 1)
        self.assertAlmostEqual(hit['checked_at'], data['checked_at'], places=3)

        forced = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=counting, force=True)
        self.assertFalse(forced['cached'])
        self.assertEqual(count['n'], 2)
        refreshed = json.loads(self.cache.read_text(encoding='utf8'))
        self.assertGreater(refreshed['checked_at'], data['checked_at'])
        self.assert_runtime_config_untouched()

        data = json.loads(self.cache.read_text(encoding='utf8'))
        data['checked_at'] = time.time() - 50
        self.cache.write_text(json.dumps(data), encoding='utf8')
        expired = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=counting, ttl=10)
        self.assertFalse(expired['cached'])
        self.assertEqual(count['n'], 3)
        long_ttl = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=counting, ttl=100000)
        self.assertTrue(long_ttl['cached'])
        self.assertEqual(count['n'], 3)
        channel = updates.check_for_updates('2.1.0rc9', self.cache, fetcher=counting,
                                             include_prerelease=False)
        self.assertFalse(channel['cached'])
        self.assertEqual(count['n'], 4)
        self.assertEqual(channel['latest_version'], '2.0.0')


class DashboardHttpEndpointTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / 'home'
        self.store = self.home / 'mcp-bridge-dev'
        self.store.mkdir(parents=True)
        self.rules = Policy((self.root,))
        self.calls = {'read': 0, 'version': 0, 'update_get': 0, 'update_check': 0}
        self.version_payload = {
            'bridge_version': dsh_mcp.__version__,
            'package_version': '2.1.0',
            'bundle_version': None,
            'plugin_version': dsh_mcp.PLUGIN_VERSION,
            'cli_version': '1.2.3',
            'protocol_version': '2026-01-26',
            'protocol_label': 'MCP Apps 2026-01-26',
            'db_schema_version': sessions.SCHEMA_VERSION,
            'install_mode': 'source',
            'plugin_version_mismatch': False,
            'plugin_version_mismatch_reason': '',
            'upgrade_command': 'git pull; python -m pip install -U -e .',
            'release_url': version_info.RELEASE_URL,
        }
        self.update_payload = {'status': 'up_to_date', 'cached': True, 'checked_at': 123}
        self.update_check_payload = {'status': 'update_available', 'cached': False, 'checked_at': 456}
        self.version_get_impl = lambda: self.version_payload
        self.update_get_impl = lambda: self.update_payload
        self.update_check_impl = lambda: self.update_check_payload
        self.read_payload = lambda page=0: dashboard.snapshot(self.store, self.rules, page=page, home=self.home)
        def read(page=0):
            self.calls['read'] += 1
            return self.read_payload(page)
        def version_get():
            self.calls['version'] += 1
            return self.version_get_impl()
        def update_get():
            self.calls['update_get'] += 1
            return self.update_get_impl()
        def update_check():
            self.calls['update_check'] += 1
            return self.update_check_impl()
        self.http, url = dashboard.server(read, version_get=version_get,
                                          update_get=update_get, update_check=update_check)
        self.port = self.http.server_port
        self.secret = url.split('#', 1)[1]
        self.thread = threading.Thread(target=self.http.serve_forever,
                                       kwargs={'poll_interval': 0.01}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.http.shutdown()
        self.http.server_close()
        self.thread.join(timeout=5)

    def request(self, method, path, token=True, headers=None, origin=None):
        merged = dict(headers or {})
        if token:
            merged['Authorization'] = 'Bearer ' + self.secret
        if origin is not None:
            merged['Origin'] = origin
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=10)
        try:
            conn.request(method, path, headers=merged)
            response = conn.getresponse()
            return response.status, response.getheader('Content-Type', ''), response.read()
        finally:
            conn.close()

    def json_response(self, method, path, **kwargs):
        status, ctype, body = self.request(method, path, **kwargs)
        self.assertIn('application/json', ctype)
        return status, json.loads(body.decode('utf-8'))

    def test_version_get_auth_same_origin_and_errors(self):
        status, payload = self.json_response('GET', '/version', token=False)
        self.assertEqual(status, 403)
        self.assertEqual(payload, {'ok': False, 'error': 'forbidden'})
        self.assertEqual(self.calls['version'], 0)
        status, _, _ = self.request('GET', '/version', origin='http://evil.example')
        self.assertEqual(status, 403)
        self.assertEqual(self.calls['version'], 0)
        status, _, _ = self.request('GET', '/version', headers={'Host': '127.0.0.1:1'})
        self.assertEqual(status, 403)
        self.assertEqual(self.calls['version'], 0)
        status, payload = self.json_response('GET', '/version')
        self.assertEqual(status, 200)
        self.assertEqual(payload, self.version_payload)
        self.assertEqual(self.calls['version'], 1)
        def broken():
            raise RuntimeError('unavailable')
        self.version_get_impl = broken
        status, payload = self.json_response('GET', '/version')
        self.assertEqual(status, 503)
        self.assertEqual(payload, {'ok': False, 'error': 'unavailable'})

    def test_update_get_reads_only_cache(self):
        status, payload = self.json_response('GET', '/update', token=False)
        self.assertEqual(status, 403)
        self.assertEqual(payload['error'], 'forbidden')
        status, payload = self.json_response('GET', '/update')
        self.assertEqual(status, 200)
        self.assertEqual(payload, self.update_payload)
        self.assertEqual(self.calls['update_get'], 1)
        self.assertEqual(self.calls['update_check'], 0)
        def broken():
            raise RuntimeError('unavailable')
        self.update_get_impl = broken
        status, payload = self.json_response('GET', '/update')
        self.assertEqual(status, 503)
        self.assertEqual(payload['ok'], False)
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['error'], 'unavailable')
        self.assertTrue(payload['message'])

        cache = self.store / updates.CACHE_FILENAME
        updates.check_for_updates('2.1.0rc9', cache, fetcher=lambda url: self._releases())
        before = cache.read_bytes()
        self.update_get_impl = lambda: updates.read_update_cache('2.1.0rc9', cache)
        status, payload = self.json_response('GET', '/update')
        self.assertEqual(status, 200)
        self.assertEqual(payload['status'], 'update_available')
        self.assertTrue(payload['cached'])
        self.assertEqual(cache.read_bytes(), before)
        self.assertEqual(self.calls['update_check'], 0)

    def _releases(self):
        return [{'tag_name': 'v2.1.0rc10', 'prerelease': True, 'draft': False,
                 'body': 'notes', 'html_url': 'https://github.com/xfx262866551/dsh-mcp/releases'},
                {'tag_name': 'v2.0.0', 'prerelease': False, 'draft': False, 'body': 'stable'}]

    def test_update_check_post_protection_and_canonical_json_errors(self):
        status, payload = self.json_response('POST', '/update/check', token=False)
        self.assertEqual(status, 403)
        self.assertEqual(payload['ok'], False)
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(payload['error'], 'forbidden')
        self.assertIn('Same-origin', payload['message'])
        self.assertEqual(self.calls['update_check'], 0)
        status, payload = self.json_response('POST', '/update/check', origin='http://evil.example')
        self.assertEqual(status, 403)
        self.assertEqual(payload['error'], 'forbidden')
        status, payload = self.json_response('POST', '/update/check', headers={'Host': 'evil'})
        self.assertEqual(status, 403)
        self.assertEqual(self.calls['update_check'], 0)
        status, payload = self.json_response('POST', '/update/check')
        self.assertEqual(status, 200)
        self.assertEqual(payload, self.update_check_payload)
        self.assertEqual(self.calls['update_check'], 1)
        def broken():
            raise RuntimeError('network down')
        self.update_check_impl = broken
        status, payload = self.json_response('POST', '/update/check')
        self.assertEqual(status, 503)
        self.assertEqual(payload, {'ok': False, 'status': 'error', 'error': 'unavailable',
                                   'message': 'Update check failed'})
        self.update_check_impl = lambda: 'not-a-json-object'
        status, payload = self.json_response('POST', '/update/check')
        self.assertEqual(status, 503)
        self.assertEqual(payload['ok'], False)
        self.assertEqual(payload['status'], 'error')
        self.assertEqual(self.calls['update_check'], 3)

    def test_data_endpoint_version_info_runtime_status_and_degraded_mode(self):
        status, ctype, _ = self.request('GET', '/data', token=False)
        self.assertEqual(status, 403)
        status, payload = self.json_response('GET', '/data')
        self.assertEqual(status, 200)
        self.assertEqual(payload['page'], 0)
        info = payload['version_info']
        self.assertEqual(info['bridge_version'], dsh_mcp.__version__)
        self.assertEqual(info['plugin_version'], dsh_mcp.PLUGIN_VERSION)
        self.assertEqual(info['db_schema_version'], sessions.SCHEMA_VERSION)
        self.assertIn('plugin_version_mismatch', info)
        self.assertEqual(payload['runtime_status']['status'], 'default')
        self.assertEqual(payload['runtime_status']['budget_mode'], 'autonomous')
        self.assertEqual(payload['runtime_status']['error'], '')

        cfg_path = self.home / runtime_config.FILENAME
        cfg_path.write_text('{not valid json', encoding='utf8')
        status, payload = self.json_response('GET', '/data')
        self.assertEqual(status, 200)
        runtime = payload['runtime_status']
        self.assertEqual(runtime['status'], 'invalid')
        self.assertEqual(runtime['budget_mode'], 'limited')
        self.assertEqual(runtime['error'], 'Runtime config is not valid JSON')
        self.assertEqual(runtime['warning'], runtime_config.INVALID_WARNING)
        self.assertEqual(payload['version_info']['bridge_version'], dsh_mcp.__version__)

        cfg_path.write_text(json.dumps({'permission_mode': 'read-only',
                                        'read_token_budget': 5000,
                                        'write_token_budget': 6000}), encoding='utf8')
        status, payload = self.json_response('GET', '/data?page=1')
        self.assertEqual(status, 200)
        self.assertEqual(payload['page'], 1)
        self.assertEqual(payload['runtime_status']['status'], 'configured')
        self.assertEqual(payload['runtime_status']['budget_mode'], 'limited')

        cfg_path.write_text(json.dumps({'permission_mode': 'read-only',
                                        'read_token_budget': 0,
                                        'write_token_budget': 0}), encoding='utf8')
        status, payload = self.json_response('GET', '/data')
        self.assertEqual(status, 200)
        self.assertEqual(payload['runtime_status']['status'], 'configured')
        self.assertEqual(payload['runtime_status']['budget_mode'], 'autonomous')
        self.assertEqual(dashboard._runtime_status(None, self.rules),
                         {'status': 'default', 'error': '', 'warning': '',
                          'budget_mode': 'autonomous'})


class UiContractTests(unittest.TestCase):
    def setUp(self):
        self.page = dashboard_ui.PAGE
        self.panel = panel_ui.render(False)
        self.card = panel_ui.render(True)
        self.bridge = panel_ui.BRIDGE
        self.panel_source = (ROOT / 'dsh_mcp' / 'panel_ui.py').read_text(encoding='utf8')
        self.panel_py = (ROOT / 'dsh_mcp' / 'panel.py').read_text(encoding='utf8')

    def test_version_bar_update_button_and_copy_upgrade_command(self):
        for html in (self.page, self.panel, self.card):
            self.assertIn('id="versionBar"', html)
            self.assertIn('id="updateBtn"', html)
            self.assertIn('检查更新', html)
            self.assertIn('复制升级命令', html)
            self.assertIn('id="copyUpgrade"', html)
            self.assertIn('copyText', html)
            self.assertIn('navigator.clipboard', html)
            self.assertIn('renderVersionBar', html)
            self.assertIn('plugin_version_mismatch', html)
            self.assertIn('插件版本不一致', html)
            self.assertIn('自主预算', html)
            self.assertIn('受限预算', html)
        self.assertIn('function renderUpdate(out)', self.page)
        for status in ('update_available', 'up_to_date', 'offline', 'rate_limited'):
            self.assertIn(status, self.page)

    def test_save_config_does_not_clear_cfg_msg(self):
        page_save = segment(self.page, 'async function saveConfig(){', 'async function loadUpdate(){')
        self.assertNotIn("$('#cfgMsg').textContent=''", page_save)
        self.assertIn('已保存并热生效', page_save)
        self.assertIn('loadConfig(true)', page_save)
        self.assertIn("if(!keepMessage)$('#cfgMsg').textContent='';", self.page)
        bridge_save = segment(self.bridge, 'async function saveConfig(){', 'let updateBusy=false;')
        self.assertNotIn("$('#cfgMsg').textContent=''", bridge_save)
        self.assertIn('renderConfigRows(res)', bridge_save)
        self.assertIn('已保存并热生效', bridge_save)
        rendered_save = segment(self.panel, 'async function saveConfig(){', 'let updateBusy=false;')
        self.assertNotIn("$('#cfgMsg').textContent=''", rendered_save)
        self.assertIn("if(!keepMessage)$('#cfgMsg').textContent='';", self.panel)

    def test_range_filters_by_time_window(self):
        self.assertIn('id="range"', self.page)
        self.assertIn('<option value="12">近 12 小时</option>', self.page)
        self.assertIn('<option value="24">近 24 小时</option>', self.page)
        summary = segment(self.page, 'function summary(){', 'function listing(){')
        self.assertIn("$('#range')?.value", summary)
        self.assertIn('r.at>=start&&r.at<end', summary)
        self.assertIn('Math.floor(data.now/step)', summary)
        self.assertIn("$('#range').onchange=()=>data&&summary()", self.page)
        self.assertIn("$('#range').onchange=()=>data&&summary()", self.panel)
        panel_summary = segment(self.panel, 'function summary(){', 'function listing(){')
        self.assertIn('r.at>=start&&r.at<end', panel_summary)

    def test_global_warning_banner_visible_on_non_config_tabs(self):
        warning_index = self.page.index('<p id="warning"')
        cfg_warning_index = self.page.index('<p id="cfgWarning"')
        overview_index = self.page.index('<section id="overview">')
        records_index = self.page.index('<section id="records">')
        config_index = self.page.index('<section id="configPane"')
        self.assertLess(warning_index, overview_index)
        self.assertLess(cfg_warning_index, overview_index)
        self.assertLess(overview_index, records_index)
        self.assertLess(records_index, config_index)
        select_tab = segment(self.page, 'function selectTab(i){', 'async function load(){')
        self.assertNotIn('#warning', select_tab)
        self.assertNotIn('#cfgWarning', select_tab)
        self.assertIn("$('#overview').hidden=i!==0", select_tab)
        self.assertIn("$('#records').hidden=i===2", select_tab)
        self.assertIn("$('#configPane').hidden=i!==2", select_tab)
        self.assertIn('renderConfigWarning(data.runtime_status.status', self.page)
        self.assertIn('renderConfigWarning', self.bridge)
        for html in (self.page, self.panel):
            self.assertIn('id="warning"', html)
            self.assertIn('id="cfgWarning"', html)
            self.assertLess(html.index('<p id="warning"'), html.index('<section id="configPane"'))

    def test_overview_and_records_merged_into_three_main_tabs(self):
        nav = segment(self.page, '<nav>', '</nav>')
        self.assertEqual(nav.count('<button'), 3)
        self.assertIn('任务总览', nav)
        self.assertIn('会话管理', nav)
        self.assertIn('实时配置', nav)
        self.assertNotIn('任务记录', nav)
        self.assertIn("['任务总览','会话管理','实时配置']", self.page)
        select_tab = segment(self.page, 'function selectTab(i){', 'async function load(){')
        self.assertIn("$('#overview').hidden=i!==0;$('#records').hidden=i===2;$('#configPane').hidden=i!==2;",
                      select_tab)
        panel_nav = segment(self.panel, '<nav>', '</nav>')
        self.assertEqual(panel_nav.count('<button'), 3)
        card_nav = segment(self.card, '<nav>', '</nav>')
        self.assertEqual(card_nav.count('<button'), 2)
        self.assertNotIn('实时配置', card_nav)

    def test_panel_check_update_action_and_structured_errors(self):
        self.assertIn('if action == "check_update":', self.panel_py)
        check_block = segment(self.panel_py, 'if action == "check_update":',
                              'rules = policy.Policy.load(b.DSH_HOME)' + chr(10) + '            providers')
        self.assertIn('updates.check_for_updates(__version__, _update_cache_path(b), force=True)',
                      check_block)
        self.assertIn('"ok": True', check_block)
        self.assertIn('**result', check_block)
        self.assertIn('version_info.summary(_version_info_snapshot(b))', check_block)
        self.assertIn('_runtime_status_snapshot(b, rules)', check_block)
        self.assertIn("tool('dsh_runtime_config',{action:'check_update'})", self.bridge)
        self.assertIn('res.ok===false', self.bridge)
        self.assertIn("res?.message||res?.error||'检查更新失败'", self.bridge)
        self.assertIn("status:'error'", self.bridge)
        self.assertIn('检查更新失败：', self.bridge)
        self.assertIn('invalid_response', self.bridge)
        self.assertIn('宿主返回了非 JSON 响应', self.bridge)
        self.assertIn('_error_json("invalid_action", "Unsupported runtime config action.")',
                      self.panel_py)
        self.assertIn('code_name = "invalid_config"', self.panel_py)
        errors = [
            panel._error_json('invalid_action', 'Unsupported runtime config action.'),
            panel._error_json('invalid_config', 'Config must be a JSON object.'),
        ]
        for raw in errors:
            parsed = json.loads(raw)
            self.assertEqual(set(parsed), {'ok', 'error', 'message'})
            self.assertFalse(parsed['ok'])
        code, message = panel._safe_error(ValueError('invalid_config'))
        self.assertEqual(code, 'invalid_config')
        self.assertEqual(panel._safe_error(KeyError('missing')),
                         ('expired', 'View code is invalid or expired.'))

    def test_panel_runtime_status_and_update_cache_path_helpers(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        home = root / 'home'
        home.mkdir()
        rules = Policy((root,))
        class FakeBridge:
            DSH_HOME = str(home)
            _STORE = None
        bridge = FakeBridge()
        self.assertEqual(panel._update_cache_path(bridge),
                         updates.default_cache_path(home))
        store = home / 'mcp-bridge-dev'
        store.mkdir()
        bridge._STORE = store
        self.assertEqual(panel._update_cache_path(bridge), store / updates.CACHE_FILENAME)
        (home / runtime_config.FILENAME).write_text('{broken', encoding='utf8')
        status = panel._runtime_status_snapshot(bridge, rules)
        self.assertEqual(status['status'], 'invalid')
        self.assertEqual(status['budget_mode'], 'limited')
        self.assertEqual(status['warning'], runtime_config.INVALID_WARNING)


if __name__ == '__main__':
    unittest.main()
