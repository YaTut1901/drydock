"""MPU-6050 scene component: reads the body link and publishes register bytes."""


class ImuMpu6050:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        self.to_guest = sdf.find("to_guest")

    def pre_update(self, info, ecm):
        return None


def get_system():
    return ImuMpu6050()
