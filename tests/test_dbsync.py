import contextlib
import io
import os
import tempfile
import unittest

from libctool.core import dbsync


def _field(result, name):
    if isinstance(result, dict):
        return result[name]
    return getattr(result, name)


def _write_get(repo, content):
    os.makedirs(repo, exist_ok=True)
    path = os.path.join(repo, 'get')
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write(content)
    os.chmod(path, 0o755)
    return path


def _fake_get_script(exit_code):
    return (
        '#!/bin/bash\n'
        'HERE="$(cd "$(dirname "$0")" && pwd)"\n'
        'cd "$HERE" || exit 1\n'
        "cat <<'EOF'\n"
        'Getting libc6_2.31-0ubuntu9_amd64\n'
        '  -> Location: http://pool.example/ubuntu/pool/main/g/glibc/libc6_2.31-0ubuntu9_amd64.deb\n'
        '  -> ID: libc6_x_amd64\n'
        '  -> Downloading package\n'
        '  -> Extracting package\n'
        '  -> Writing libc /lib/x86_64-linux-gnu/libc.so.6 to db/libc6_x_amd64.so\n'
        '  -> ID: libc6_x_amd64\n'
        "  -> Already have this version, 'rm ...' to force\n"
        'EOF\n'
        'mkdir -p db\n'
        "printf 'ELF' > db/libc6_x_amd64.so\n"
        "printf 'info' > db/libc6_x_amd64.info\n"
        'exit %d\n' % exit_code
    )


UBUNTU_LISTING = '\n'.join([
    '<a href="libc6_2.31-0ubuntu9_amd64.deb">libc6_2.31-0ubuntu9_amd64.deb</a>',
    '<a href="libc6_2.31-0ubuntu9.1_amd64.deb">libc6_2.31-0ubuntu9.1_amd64.deb</a>',
    '<a href="libc6_2.32-0ubuntu3_amd64.deb">libc6_2.32-0ubuntu3_amd64.deb</a>',
    '<a href="libc6_2.31-0ubuntu9_i386.deb">libc6_2.31-0ubuntu9_i386.deb</a>',
    '<a href="libc6_2.31-0ubuntu9_amd64.deb">libc6_2.31-0ubuntu9_amd64.deb</a>',
    '<a href="foo.deb">foo.deb</a>',
    '<a href="libc6_2.29-0ubuntu1_amd64.deb</a>">libc6_2.29-0ubuntu1_amd64.deb</a>',
    '',
])

DEBIAN_LISTING = '\n'.join([
    '<a href="libc6_2.28-10_amd64.deb">libc6_2.28-10_amd64.deb</a>',
    '<a href="libc6_2.27-3_amd64.deb">libc6_2.27-3_amd64.deb</a>',
    '',
])

FAKE_GET = (
    'ubuntu() {\n'
    '  get_all_debian ubuntu-glibc http://pool.example/ubuntu/ libc6\n'
    '}\n'
    'debian() {\n'
    '  get_all_debian debian-glibc http://pool.example/debian/ libc6\n'
    '}\n'
)


class DbSyncTest(unittest.TestCase):
    def test_proxied_url(self):
        url = 'https://github.com/niklasb/libc-database'
        self.assertEqual(
            dbsync.proxied_url(url, 'https://gh-proxy.com'),
            'https://gh-proxy.com/https://github.com/niklasb/libc-database',
        )
        self.assertEqual(
            dbsync.proxied_url(url, 'https://gh-proxy.com/'),
            'https://gh-proxy.com/https://github.com/niklasb/libc-database',
        )
        self.assertEqual(dbsync.proxied_url(url, ''), url)
        self.assertEqual(dbsync.proxied_url(url, None), url)
        self.assertEqual(
            dbsync.proxied_url(url),
            dbsync.DEFAULT_GH_PROXY.rstrip('/') + '/' + url,
        )

    def test_repo_is_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(dbsync.repo_is_ready(tmp))
            _write_get(tmp, '#!/bin/bash\nexit 0\n')
            self.assertTrue(dbsync.repo_is_ready(tmp))

    def test_count_candidates(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write_get(tmp, FAKE_GET)
            fetched = []

            def fetch(url):
                fetched.append(url)
                if 'ubuntu' in url:
                    return UBUNTU_LISTING
                if 'debian' in url:
                    return DEBIAN_LISTING
                raise AssertionError('unexpected url: %s' % url)

            ubuntu = dbsync.count_candidates(tmp, ('ubuntu',), fetch=fetch)
            self.assertEqual(ubuntu, 4)
            self.assertTrue(fetched)
            self.assertTrue(all('ubuntu' in url for url in fetched))
            self.assertTrue(all('debian' not in url for url in fetched))

            fetched[:] = []
            debian = dbsync.count_candidates(tmp, ('debian',), fetch=fetch)
            self.assertEqual(debian, 2)
            self.assertTrue(fetched)
            self.assertTrue(all('debian' in url for url in fetched))

            def boom(url):
                raise RuntimeError('network is down')

            self.assertIsNone(dbsync.count_candidates(tmp, ('ubuntu',), fetch=boom))

    def test_parse_get_ids(self):
        self.assertEqual(
            dbsync.parse_get_ids('  -> ID: libc6_2.31-0ubuntu9_amd64'),
            'libc6_2.31-0ubuntu9_amd64',
        )
        self.assertIsNone(dbsync.parse_get_ids(
            '  -> Location: http://pool.example/ubuntu/pool/main/g/glibc/libc6_x_amd64.deb'
        ))
        self.assertIsNone(dbsync.parse_get_ids('  -> Downloading package'))
        self.assertIsNone(dbsync.parse_get_ids(''))
        self.assertIsNone(dbsync.parse_get_ids('random unrelated output'))

    def test_render_bar(self):
        self.assertNotIn('\n', dbsync.render_bar(0, 100))
        self.assertNotIn('\n', dbsync.render_bar(50, 100))
        self.assertNotIn('\n', dbsync.render_bar(100, 100))
        self.assertIn('0%', dbsync.render_bar(0, 100))
        self.assertIn('50%', dbsync.render_bar(50, 100))
        self.assertIn('100%', dbsync.render_bar(100, 100))
        clamped = dbsync.render_bar(150, 100)
        self.assertIn('100%', clamped)
        self.assertNotIn('150%', clamped)
        for total in (0, -1):
            indeterminate = dbsync.render_bar(0, total)
            self.assertTrue(indeterminate)
            self.assertNotIn('\n', indeterminate)
            self.assertNotIn('%', indeterminate)
        truncated = dbsync.render_bar(10, 100, label='x' * 300, width=28)
        self.assertLessEqual(len(truncated), 100)
        self.assertNotIn('\n', truncated)

    def test_sync_repo_success_and_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, 'repo')
            _write_get(repo, _fake_get_script(0))
            log_path = os.path.join(tmp, 'sync.log')
            stream = io.StringIO()
            result = dbsync.sync_repo(
                repo,
                categories=('ubuntu',),
                log_path=log_path,
                progress=False,
                stream=stream,
            )
            self.assertTrue(_field(result, 'ok'))
            self.assertEqual(_field(result, 'done'), 2)
            self.assertEqual(_field(result, 'db_entries'), 1)
            self.assertTrue(os.path.isfile(log_path))
            with open(log_path, encoding='utf-8', errors='replace') as handle:
                log_text = handle.read()
            self.assertIn('Downloading package', log_text)
            self.assertIn('  -> ID: libc6_x_amd64', log_text)
            self.assertNotIn('Downloading package', stream.getvalue())

        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, 'repo')
            _write_get(repo, _fake_get_script(3))
            stream = io.StringIO()
            result = dbsync.sync_repo(
                repo,
                categories=('ubuntu',),
                log_path=os.path.join(tmp, 'sync.log'),
                progress=False,
                stream=stream,
            )
            self.assertFalse(_field(result, 'ok'))
            self.assertEqual(_field(result, 'returncode'), 3)

    def test_main_returns_zero_and_prints_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = os.path.join(tmp, 'repo')
            _write_get(repo, _fake_get_script(0))
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                code = dbsync.main([
                    '--repo', repo,
                    '--no-clone',
                    '--no-progress',
                    '--categories', 'ubuntu',
                    '--log', os.path.join(tmp, 'main.log'),
                ])
            self.assertEqual(code, 0)
            self.assertIn('libc-database', err.getvalue())


if __name__ == '__main__':
    unittest.main()
