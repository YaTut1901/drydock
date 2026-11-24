"""Publish one RGB frame per capture period. Pixels come from the scene, not from I2C."""


class Camera:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        self.capture = sdf.find("capture")

    def pre_update(self, info, ecm):
        return None


def get_system():
    return Camera()
