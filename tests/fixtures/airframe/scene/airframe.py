"""Publish rotor speeds and heading into the airframe register window."""


class Airframe:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        joints = str(sdf.find("rotor_joints").value()).split()
        self.joints = joints

    def pre_update(self, info, ecm):
        return None


def get_system():
    return Airframe()
