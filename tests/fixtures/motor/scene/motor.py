"""Decode guest motor commands and publish them on the motor_cmd port."""


class Motor:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        self.from_guest = sdf.find("from_guest")
        self.motor_cmd = sdf.find("port_motor_cmd")

    def pre_update(self, info, ecm):
        return None


def get_system():
    return Motor()
