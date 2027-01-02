#!/usr/bin/env python3
# eNMEA2000 SCA component (REDHAWK): AVR in (TCP client to the ADS-B simulator) -> 1090 MHz PPM CU8 I/Q out on iq_out at 2 Msps, paced. Software only.
import collections, queue, socket, socketserver, subprocess, threading, time
import numpy as np
from ossie.resource import start_component
import bulkio
import logging
from AdsbModulator_base import *

from adsb import ppm, sdrtx
from adsb.receiver import avr_lines

BLOCK = 0.01


class AdsbModulator_i(AdsbModulator_base):
    def constructor(self):
        self.tx = sdrtx.Transmitter(float(self.amplitude), float(self.noise))
        self.tx.client = 'bulkio'
        self.rng = np.random.default_rng()
        self.deadline = None
        threading.Thread(target=self.feed, daemon=True).start()
        self.sri = bulkio.sri.create('adsb_iq', ppm.RATE)
        self.sri.mode = 1
        self.sri.xdelta = 1.0 / ppm.RATE

    def feed(self):
        # Read the properties at every (re)connection: they may be configured after the constructor.
        while True:
            try:
                with socket.create_connection((self.avr_host, int(self.avr_port)), timeout=30) as sock:
                    for frame, _ in avr_lines(sock.makefile('r')):
                        if self._get_started():
                            self.tx.ingest(frame)
            except OSError:
                pass
            time.sleep(5)

    def process(self):
        size = int(ppm.RATE * BLOCK)
        if self.deadline is None:
            self.port_iq_out.pushSRI(self.sri)
            self.deadline = time.monotonic()
        self.port_iq_out.pushPacket(self.tx.block(size, self.rng), bulkio.timestamp.now(), False, self.sri.streamID)
        self.deadline += BLOCK
        delay = self.deadline - time.monotonic()
        if delay < -0.5:
            self.deadline = time.monotonic()
        elif delay > 0:
            time.sleep(delay)
        return NORMAL

    def stop(self):
        AdsbModulator_base.stop(self)
        self.deadline = None
        while not self.tx.frames.empty():
            self.tx.frames.get_nowait()


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.INFO)
    start_component(AdsbModulator_i)
