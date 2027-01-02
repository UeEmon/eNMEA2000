import socket
import tempfile
import struct
import sys
import threading
import time
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.append(str(Path(__file__).resolve().parents[1].parent / 'simulator'))
import server


class RtlTcpTests(unittest.TestCase):
    """The I/Q output behaves like a real RTL-SDR behind rtl_tcp."""

    def setUp(self):
        self.data = tempfile.TemporaryDirectory()
        server.DATA = Path(self.data.name)
        server.state = server.State()
        self.srv = server.TCPServer(('127.0.0.1', 0), server.IQOutput)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.sock = socket.create_connection(self.srv.server_address, 5)

    def tearDown(self):
        self.sock.close()
        self.srv.shutdown()
        self.data.cleanup()

    def test_dongle_info_is_r820t(self):
        self.assertEqual(struct.unpack('>4sII', self.sock.recv(12, socket.MSG_WAITALL)), (b'RTL0', 5, 29))

    def test_invalid_rate_and_other_frequency_keep_the_stream(self):
        self.sock.recv(12, socket.MSG_WAITALL)
        self.sock.sendall(struct.pack('>BI', 2, 768000) + struct.pack('>BI', 1, 161000000))
        time.sleep(0.3)
        self.assertEqual(server.state.rate, server.RATE)       # refused like librtlsdr, still 288000
        self.assertIn('Unsupported sample rate', server.state.error)
        self.assertTrue(self.sock.recv(4096))                  # still streaming


if __name__ == '__main__':
    unittest.main()
