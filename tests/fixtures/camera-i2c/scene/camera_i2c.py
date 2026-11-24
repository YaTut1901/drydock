"""I2C sensor control stays on from_guest; the frame is published on the capture topic."""


class CameraI2c:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        self.from_guest = sdf.find("from_guest")
        self.capture = sdf.find("capture")

    def pre_update(self, info, ecm):
        return None


def get_system():
    return CameraI2c()
