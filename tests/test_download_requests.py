import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app import speedtest


class Proxy(ThreadingHTTPServer):
    """HTTP proxy standing in for Cloudflare: refuses large or too many requests."""
    daemon_threads = True

    def __init__(self, largest, allowed=10_000):
        self.largest, self.allowed, self.sizes = largest, allowed, []
        super().__init__(('127.0.0.1', 0), Handler)
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def do_GET(self):
        size = int(self.path.rsplit('=', 1)[1])
        self.server.sizes.append(size)
        code = 403 if size > self.server.largest else 200
        if code == 200 and sum(s <= self.server.largest for s in self.server.sizes) > self.server.allowed:
            code = 429
        self.send_response(code)
        self.send_header('Content-Length', str(size if code == 200 else 0))
        self.end_headers()
        try:
            while code == 200 and size > 0:          # about 100 Mbps
                part = min(size, 125_000)
                self.wfile.write(bytes(part))
                size -= part
                time.sleep(0.01)
        except OSError:
            pass

    def log_message(self, *args):
        pass


class DownloadRequestsTest(unittest.TestCase):
    def run_test(self, largest, allowed=10_000, streams=2, warmup=0.3):
        proxy = Proxy(largest, allowed)
        self.addCleanup(proxy.server_close)
        self.addCleanup(proxy.shutdown)
        with patch.dict('os.environ', {'no_proxy': '', 'NO_PROXY': ''}), \
                patch.object(speedtest, 'DOWNLOAD_ENDPOINTS', [('CF', 'http://cf.test/__down?bytes={size}')]), \
                patch.object(speedtest, '_CF_SIZES', (2_500_000, 1_000_000)):
            speed, _ = speedtest.test_download('127.0.0.1', proxy.server_port, duration=1.5, samples=1,
                                               warmup=warmup, streams=streams)
        return speed, proxy.sizes

    def test_requests_continue_until_the_time_is_over(self):
        speed, sizes = self.run_test(largest=2_500_000)
        self.assertGreater(len(sizes), 4)
        self.assertTrue(100 < speed < 210, speed)

    def test_smaller_size_after_a_refusal(self):
        speed, sizes = self.run_test(largest=1_000_000, streams=1)
        self.assertEqual(sizes[:2], [2_500_000, 1_000_000])
        self.assertEqual(sizes.count(2_500_000), 1)
        self.assertGreater(speed, 50)

    def test_rate_limit_keeps_what_was_measured(self):
        # Four 2.5 MB responses (20 reads each), then HTTP 429. Use a
        # controlled clock so CI speed cannot push us below the 0.5 s floor.
        with patch.object(speedtest, 'time') as clock:
            clock.perf_counter.side_effect = [i / 50 for i in range(81)]
            speed, sizes = self.run_test(largest=2_500_000, allowed=4, streams=1)
        self.assertEqual(len(sizes), 5)
        self.assertEqual(speed, round((10_000_000 - 15 * 131_072) * 8 / 1_300_000, 2))

    def test_short_rate_limited_sample_is_rejected(self):
        with patch.object(speedtest, 'time') as clock:
            clock.perf_counter.side_effect = [i / 100 for i in range(21)]
            with self.assertRaisesRegex(RuntimeError, 'Insufficient data'):
                self.run_test(largest=2_500_000, allowed=1, streams=1, warmup=0)

    def test_upload_rejection_is_not_a_speed(self):
        with patch.object(speedtest.requests, 'post') as post:
            response = post.return_value.__enter__.return_value
            response.raise_for_status.side_effect = speedtest.requests.HTTPError('403')
            with self.assertRaisesRegex(RuntimeError, '403'):
                speedtest.test_upload('127.0.0.1', 1)

    def test_refused_at_every_size_is_an_error(self):
        with self.assertRaisesRegex(RuntimeError, '403'):
            self.run_test(largest=0)


if __name__ == '__main__':
    unittest.main()
