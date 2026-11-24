"""Publish one PCM period. Samples are signed 16-bit little-endian."""


class Microphone:
    def configure(self, entity, sdf, ecm, event_mgr):
        self.entity = entity
        self.capture = sdf.find("capture")

    def pre_update(self, info, ecm):
        return None


def get_system():
    return Microphone()
