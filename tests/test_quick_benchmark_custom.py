import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from flask import Flask

from app import database, scheduler


class QuickBenchmarkCustomProviderTest(unittest.TestCase):
    """The manual quick test must work when Gluetun reads wg0.conf."""

    def _run(self, active, upload=(45.6, [])):
        old = database._db_path
        with tempfile.TemporaryDirectory() as folder:
            try:
                database.init_db(str(Path(folder) / 'x.db'))
                app = Flask(__name__)
                app.config.update(GLUETUN_CONTAINER='gluetun-2', GLUETUN_HOST='h', GLUETUN_PROXY_PORT=8889)
                with patch('app.gluetun.get_active_server', return_value=active), \
                        patch('app.gluetun.get_public_ips', return_value=('193.0.2.1', None)), \
                        patch('app.notify.send_quick_check_notification'), \
                        patch('app.gluetun.switch_server') as switch, \
                        patch('app.speedtest.test_upload', side_effect=[upload]), \
                        patch.object(scheduler, '_test_direct_proxy', return_value=321.5):
                    scheduler.run_quick_check_now(app)
                switch.assert_not_called()
                with database.get_db() as db:
                    return [tuple(r) for r in db.execute(
                        'SELECT server_name, download_mbps, upload_mbps, test_method, public_ip FROM speed_tests')]
            finally:
                database._db_path = old

    def test_unnamed_server_is_recorded_under_the_container(self):
        self.assertEqual(self._run(None), [('gluetun-2', 321.5, 45.6, 'proxy_qc', '193.0.2.1')])

    def test_failed_upload_keeps_the_download_result(self):
        self.assertEqual(self._run(None, RuntimeError('upload'))[0][1:3], (321.5, None))

    def test_named_server_keeps_its_name(self):
        self.assertEqual(self._run('Toronto')[0][0], 'Toronto')


if __name__ == '__main__':
    unittest.main()
