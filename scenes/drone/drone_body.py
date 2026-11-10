"""Scripted flight for drone_body. This module is the source of the sensor fields."""

import math

from gz.math7 import Pose3d, Quaterniond, Vector3d
from gz.msgs10.stringmsg_pb2 import StringMsg
from gz.sim8 import Joint, Link, Model
from gz.transport13 import Node

_RADIUS = 1.5
_YAW_RATE = 0.45
_CLIMB = 0.8


class DroneBody:
    def __init__(self):
        self.model = None
        self.link = None
        self.rotors = []
        self.publish_hz = 50.0
        self.node = Node()
        self.publisher = None
        self.prev_q = None
        self.last_pub = -1.0

    def configure(self, entity, sdf, ecm, event_mgr):
        del event_mgr
        self.model = Model(entity)
        name = self.model.name(ecm)
        self.link = Link(self.model.canonical_link(ecm))
        if sdf.has_element("publish_hz"):
            self.publish_hz = float(sdf.get_double("publish_hz"))
        topic = f"/drydock/{name}/state"
        self.publisher = self.node.advertise(topic, StringMsg)
        for index in range(4):
            joint_entity = self.model.joint_by_name(ecm, f"rotor_{index}_joint")
            if joint_entity:
                self.rotors.append(Joint(joint_entity))
        print(f"drone_body: publishing {topic}", flush=True)

    def pre_update(self, info, ecm):
        if info.paused or self.model is None:
            return
        t = info.sim_time.total_seconds()
        dt = info.dt.total_seconds()
        pose, rpm = _flight(t)
        quat = Quaterniond(pose.rot())
        omega = _body_rate(self.prev_q, quat, dt)
        self.prev_q = quat
        self.model.set_world_pose_cmd(ecm, pose)
        self.link.set_angular_velocity(ecm, Vector3d(*omega))
        for index, joint in enumerate(self.rotors):
            rad_s = rpm[index] * 2.0 * math.pi / 60.0
            joint.set_velocity(ecm, [rad_s if index % 2 == 0 else -rad_s])
        period = 1.0 / self.publish_hz if self.publish_hz > 0 else 0.02
        if self.last_pub >= 0.0 and t - self.last_pub < period:
            return
        self.last_pub = t
        msg = StringMsg()
        msg.data = _format_state(t, omega, quat, rpm)
        self.publisher.publish(msg)


def _flight(t):
    """Circle at about 2 m, nose along the tangent, props varying around 4500 rpm."""
    x = _RADIUS * math.cos(_YAW_RATE * t)
    y = _RADIUS * math.sin(_YAW_RATE * t)
    z = 2.0 + 0.2 * math.sin(_CLIMB * t)
    yaw = _YAW_RATE * t + math.pi / 2.0
    pitch = 0.12 * math.sin(_CLIMB * t)
    roll = 0.08 * math.cos(0.5 * t)
    pose = Pose3d()
    pose.set(x, y, z, roll, pitch, yaw)
    rpm = tuple(4500.0 + 350.0 * math.sin(3.0 * t + index * 1.2) for index in range(4))
    return pose, rpm


def _body_rate(prev, current, dt):
    if prev is None or dt <= 1e-6:
        return (0.0, 0.0, 0.0)
    delta = prev.inverse() * current
    axis, angle = delta.axis_angle()
    if angle > math.pi:
        angle -= 2.0 * math.pi
    scale = angle / dt
    return (axis.x() * scale, axis.y() * scale, axis.z() * scale)


def _format_state(t, omega, quat, rpm):
    gyro = ",".join(f"{value:.5f}" for value in omega)
    orientation = ",".join(f"{value:.5f}" for value in (quat.w(), quat.x(), quat.y(), quat.z()))
    props = ",".join(f"{value:.1f}" for value in rpm)
    return f"t={t:.3f} angular_velocity={gyro} orientation={orientation} propeller_rpm={props}"


def get_system():
    return DroneBody()
