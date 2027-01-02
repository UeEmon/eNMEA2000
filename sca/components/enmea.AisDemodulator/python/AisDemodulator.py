#!/usr/bin/env python3
# eNMEA2000 SCA component (REDHAWK): CU8 I/Q in on iq_in -> AIS-catcher (stdin) -> NMEA over UDP to the receiver router.
import collections, queue, socket, socketserver, subprocess, threading, time
import numpy as np
from ossie.resource import start_component
import bulkio
import logging
from AisDemodulator_base import *


class AisDemodulator_i(AisDemodulator_base):
    def constructor(self):
        self.catcher = None

    def start(self):
        AisDemodulator_base.start(self)
        self.catcher = subprocess.Popen(
            ['AIS-catcher', '-q', '-c', 'AB', '-s', str(int(self.sample_rate)), '-r', 'CU8', '.',
             '-u', self.udp_host, str(int(self.udp_port)), '-X', 'off'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def process(self):
        packet = self.port_iq_in.getPacket(1.0)
        if packet is None or packet.dataBuffer is None:
            return NOOP
        if self.catcher and self.catcher.poll() is None:
            try:
                self.catcher.stdin.write(bytes(packet.dataBuffer))
            except (BrokenPipeError, OSError):
                pass
        return NORMAL

    def stop(self):
        AisDemodulator_base.stop(self)
        if self.catcher:
            self.catcher.terminate()
            self.catcher = None


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.INFO)
    start_component(AisDemodulator_i)
