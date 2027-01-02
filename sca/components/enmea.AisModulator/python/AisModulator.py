#!/usr/bin/env python3
# eNMEA2000 SCA component (REDHAWK): AIS NMEA in (TCP) -> GMSK CU8 I/Q out on the BulkIO port iq_out, paced in real time. Software only.
import collections, queue, socket, socketserver, subprocess, threading, time
import numpy as np
from ossie.resource import start_component
import bulkio
import logging
from AisModulator_base import *

import modulator

BLOCK = 0.01  # seconds per pushPacket


class AisModulator_i(AisModulator_base):
    def constructor(self):
        self.packets = queue.Queue(256)
        self.counts = collections.Counter()
        self.rng = np.random.default_rng()
        self.pending = np.zeros(0, dtype=complex)
        self.deadline = None
        component = self

        class Input(socketserver.StreamRequestHandler):
            def handle(self):
                assembler = modulator.Assembler()
                try:
                    while True:
                        line = self.rfile.readline(1026)
                        if not line or len(line) > 1024:
                            break
                        component.ingest(line, assembler)
                except OSError:
                    pass

        class Server(socketserver.ThreadingTCPServer):
            allow_reuse_address, daemon_threads = True, True

        self.server = Server(('0.0.0.0', int(self.nmea_port)), Input)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.sri = bulkio.sri.create('ais_iq', int(self.sample_rate))
        self.sri.mode = 1  # complex: interleaved CU8 I/Q
        self.sri.xdelta = 1.0 / int(self.sample_rate)

    def ingest(self, raw, assembler):
        self.counts['sentences'] += 1
        try:
            packet = assembler.feed(raw)
        except (ValueError, UnicodeError):
            self.counts['invalid'] += 1
            return
        if packet and self._get_started():
            try:
                self.packets.put_nowait((time.monotonic(), packet))
            except queue.Full:
                self.counts['dropped'] += 1

    def process(self):
        rate = int(self.sample_rate)
        size = int(rate * BLOCK)
        if self.deadline is None:
            self.port_iq_out.pushSRI(self.sri)
            self.deadline = time.monotonic()
        if not len(self.pending):
            try:
                stamp, packet = self.packets.get_nowait()
                if time.monotonic() - stamp <= 10:
                    self.pending = modulator.waveform(*packet, rate=rate, amplitude=float(self.amplitude))
                    self.counts['modulated'] += 1
            except queue.Empty:
                pass
        block = np.zeros(size, dtype=complex)
        n = min(len(self.pending), size)
        block[:n], self.pending = self.pending[:n], self.pending[n:]
        self.port_iq_out.pushPacket(modulator.cu8(block, float(self.noise), self.rng), bulkio.timestamp.now(),
                                    False, self.sri.streamID)
        self.deadline += BLOCK
        delay = self.deadline - time.monotonic()
        if delay < -0.2:
            self.deadline = time.monotonic()  # behind: drop time, like rtl_tcp's dropped buffers
        elif delay > 0:
            time.sleep(delay)
        return NORMAL

    def stop(self):
        AisModulator_base.stop(self)
        self.deadline = None
        self.pending = np.zeros(0, dtype=complex)
        while not self.packets.empty():
            self.packets.get_nowait()


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.INFO)
    start_component(AisModulator_i)
