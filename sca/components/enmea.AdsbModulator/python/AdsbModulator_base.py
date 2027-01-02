#!/usr/bin/env python3
#
# AUTO-GENERATED CODE.  DO NOT MODIFY!
#
# Source: AdsbModulator.spd.xml
from ossie.cf import CF
from ossie.cf import CF__POA
from ossie.utils import uuid

from ossie.component import Component
from ossie.threadedcomponent import *
from ossie.properties import simple_property

import queue, copy, time, threading
from ossie.resource import usesport, providesport, PortCallError
import bulkio

class AdsbModulator_base(CF__POA.Resource, Component, ThreadedComponent):
        # These values can be altered in the __init__ of your derived class

        PAUSE = 0.0125 # The amount of time to sleep if process return NOOP
        TIMEOUT = 5.0 # The amount of time to wait for the process thread to die when stop() is called
        DEFAULT_QUEUE_SIZE = 100 # The number of BulkIO packets that can be in the queue before pushPacket will block

        def __init__(self, identifier, execparams):
            loggerName = (execparams['NAME_BINDING'].replace('/', '.')).rsplit("_", 1)[0]
            Component.__init__(self, identifier, execparams, loggerName=loggerName)
            ThreadedComponent.__init__(self)

            # self.auto_start is deprecated and is only kept for API compatibility
            # with 1.7.X and 1.8.0 components.  This variable may be removed
            # in future releases
            self.auto_start = False
            # Instantiate the default implementations for all ports on this component
            self.port_iq_out = bulkio.OutOctetPort("iq_out")
            self.port_iq_out._portLog = self._baseLog.getChildLogger('iq_out', 'ports')

        def start(self):
            Component.start(self)
            ThreadedComponent.startThread(self, pause=self.PAUSE)

        def stop(self):
            Component.stop(self)
            if not ThreadedComponent.stopThread(self, self.TIMEOUT):
                raise CF.Resource.StopError(CF.CF_NOTSET, "Processing thread did not die")

        def releaseObject(self):
            try:
                self.stop()
            except Exception as e:
                self._baseLog.exception("Error stopping")
            Component.releaseObject(self)

        ######################################################################
        # PORTS
        # 
        # DO NOT ADD NEW PORTS HERE.  You can add ports in your derived class, in the SCD xml file, 
        # or via the IDE.

        port_iq_out = usesport(name="iq_out",
                               repid="IDL:BULKIO/dataOctet:1.0",
                               type_="data")

        ######################################################################
        # PROPERTIES
        # 
        # DO NOT ADD NEW PROPERTIES HERE.  You can add properties in your derived class, in the PRF xml file
        # or by using the IDE.
        avr_host = simple_property(id_="avr_host",
                                   name="avr_host",
                                   type_="string",
                                   defvalue="simulator",
                                   mode="readwrite",
                                   action="external",
                                   kinds=("property",))


        avr_port = simple_property(id_="avr_port",
                                   name="avr_port",
                                   type_="ulong",
                                   defvalue=30002,
                                   mode="readwrite",
                                   action="external",
                                   kinds=("property",))


        amplitude = simple_property(id_="amplitude",
                                    name="amplitude",
                                    type_="double",
                                    defvalue=0.6,
                                    mode="readwrite",
                                    action="external",
                                    kinds=("property",))


        noise = simple_property(id_="noise",
                                name="noise",
                                type_="double",
                                defvalue=0.0,
                                mode="readwrite",
                                action="external",
                                kinds=("property",))




