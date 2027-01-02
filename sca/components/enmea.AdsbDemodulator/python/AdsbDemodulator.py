#!/usr/bin/env python3
# eNMEA2000 SCA component (REDHAWK): CU8 I/Q in on iq_in -> Mode S frames -> AVR lines over UDP to the receiver router.
import collections, queue, socket, socketserver, subprocess, threading, time
import numpy as np
from ossie.resource import start_component
import bulkio
import logging
from AdsbDemodulator_base import *

from adsb import ppm


class AdsbDemodulator_i(AdsbDemodulator_base):
    def constructor(self):
        self.demod = ppm.StreamDemodulator()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

    def process(self):
        packet = self.port_iq_in.getPacket(1.0)
        if packet is None or packet.dataBuffer is None:
            return NOOP
        for frame in self.demod.feed(bytes(packet.dataBuffer)):
            try:
                self.sock.sendto(f'*{frame.upper()};\n'.encode(), (self.udp_host, int(self.udp_port)))
            except OSError:
                pass
        return NORMAL


if __name__ == '__main__':
    logging.getLogger().setLevel(logging.INFO)
    start_component(AdsbDemodulator_i)
