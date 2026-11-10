![Drydock](docs/logo.jpg)

Drydock runs the full development path of an autonomous or semiautonomous device: from a scene and an image to a fleet of machines that already move on their own.

A dry dock is where a vessel is built, fitted, and trialed before it joins the fleet. The same thing happens here:

- **An image**, as in Docker. One guest Linux that boots under QEMU and is later flashed to a board. The drivers and the program in the image are the ones that run on the hardware.
- **Orchestration**, as in Kubernetes. One helmsman holds the pipeline and keeps each device on its declared course. The state lives in YAML, not in a pile of manual steps.
- **A fleet**. Every device that leaves the dock is a vessel. The tool builds that fleet and commands it, rather than running a one-off simulation.

The first vessel is an FPV drone. Gazebo flies it, the state enters the guest through emulated devices, a logger inside the guest writes a human-readable log, and that log is visible on the host. One command brings the pipeline up, and one command shuts it down. Below are the limits of the first version and the order of work.

## Decisions

- The engine is **Gazebo Sim** (the current LTS at the start of the work). A scene is an SDF world: one file, or a directory of models and plugins. Physics lives in the engine. There is no separate dynamics process. Gazebo provides rigid-body physics, a graphical client, and a server mode, and it stays lighter than Unity, Unreal, and Isaac Sim.
- The MVP mode is graphical: a window in which the scene is visible. `mode: headless` is in the config and reserved for a second mode. The first version does not start it.
- The guest is a full machine image under **QEMU** (`virt`, aarch64), supplied as a ready image file. Building the image from the config is a later step, not part of the MVP.
- The image must be flashable to a board: the same rootfs, kernel, drivers, and userspace programs. QEMU and the board differ only in the device tree. The device nodes that userspace sees match.
- The link is one way: scene, then guest devices, then the logger. The guest does not control the scene.
- One pair: one scene object and one distro instance.
- The logger is a process inside the guest. The image starts it with systemd. The format is text lines that show the time and the channel values.
- The host is Linux. Start and stop are one command from YAML.

Godot 4 stays a fallback if a game-style scene editor is needed. The YAML contract, the bridge, and the guest do not depend on the engine: the bridge reads the object state, not the internals of Gazebo.

## What the MVP includes

- The command starts Gazebo with a window, QEMU with a ready image, and the host bridge.
- The scene in the config is the only source of object state. Motion, propeller speed, and orientation come from the scene files.
- The bridge finds the object by name, reads the agreed fields, and writes them into the backend of the emulated devices.
- Inside the guest, a driver publishes that data as ordinary devices. The logger reads them and appends the log.
- The log is visible on the host without logging into the guest.
- The stop command shuts down all three processes.

Outside the MVP: headless mode, building the distro from YAML, a return path (commands to the propellers), several object–distro pairs, flashing a real board, and a required sample rate.

## Architecture

```mermaid
flowchart LR
  yaml["sim.yaml"] --> ctl["drydock up"]
  ctl --> gz["Gazebo Sim, graphical mode"]
  ctl --> bridge["Host bridge"]
  ctl --> qemu["QEMU virt, aarch64"]
  scene["Scene: file or directory"] --> gz
  gz -->|"object state"| bridge
  bridge -->|"device registers"| qemu
  qemu --> guest["Guest kernel and drivers"]
  guest --> devices["IIO devices"]
  devices --> logger["Logger in the guest"]
  logger --> log["Text log"]
```



Three processes run on the host: the simulator, the bridge, and QEMU. The logger is a fourth process, already inside the guest. The orchestrator does not replace them and does not SSH into the guest to start the logger.

## Data flow

1. The orchestrator reads the YAML, checks that the scene file and the image file exist, and checks that `mode` is `gui`.
2. Gazebo loads the world. All object behavior (physics, scripted flight, propeller animation) lives in that scene.
3. The bridge subscribes to the state of the entity named in `binding.object`. If the entity or a required field is missing, the bridge exits with an error and the orchestrator stops the rest.
4. The bridge builds a frame and hands it to the QEMU socket backends. The emulated I2C devices update their registers.
5. The driver in the guest sees the same registers it would see on a board, and publishes channels through the IIO subsystem.
6. The logger reads the channels and appends a line to `/var/log/drydock/sensors.log`.
7. The log directory is mounted through virtiofs only when that device is present. On a board there is no virtiofs, the mount unit does not start, and the log stays on the local disk. The image therefore does not fork into two variants.

The frame rate is not a requirement for the MVP. The example config uses 50 Hz as the bridge default so the stream stays steady.

## Scene contract

A scene is a Gazebo world. The path in the config points at an `.sdf` file or a world directory.

The bound object is an entity with a stable name. The bridge reads only these fields:


| Field              | Meaning                                        | Where it goes in the drone example |
| ------------------ | ---------------------------------------------- | ---------------------------------- |
| `angular_velocity` | Angular velocity in the body frame, rad/s, xyz | Gyroscope                          |
| `orientation`      | Orientation, quaternion                        | Heading                            |
| `propeller_rpm`    | Four numbers, motor speed                      | Propeller speeds                   |


These fields must exist on the model in the scene itself (world components or a model plugin). The bridge does not invent physics and does not substitute zeros for a missing field.

<p align="center">
  <img src="docs/scene.png" alt="Gazebo scene with drone_body" width="720">
</p>

## Guest contract

The image is a ready `qcow2` at the path in the config. It already contains:

- a kernel with drivers for two I2C devices on the `virt` machine bus;
- `imu0`, a gyroscope. The register map matches a chip that already has a mainline IIO driver. The concrete chip is fixed at the start of stage 2; the reference is a compact register map such as the MPU-6050;
- `airframe0`, a small custom I2C device in the image: four motor speeds and a heading. The same kernel module is in the board image and attaches at the same address on the bus;
- the `drydock-logger.service` service, `Type=simple`, which starts after the IIO devices appear;
- a virtiofs mount unit on `/var/log/drydock`, conditioned on the device being present.

The logger writes lines like this:

```text
2026-11-10T12:00:00.120Z object=drone_body gyro_xyz_rads=0.010,-0.020,0.400 prop_rpm=1200,1180,1210,1195 yaw_pitch_roll_deg=15.2,1.0,-0.4
```

<p align="center">
  <img src="docs/sensors-log.png" alt="sensors.log on the host" width="720">
</p>

That is enough to compare the log by eye with what is happening in the simulator window.

## Config

One file describes every primitive of the first version. The key names below are the orchestrator contract.

```yaml
scene:
  path: scenes/drone          # .sdf file or world directory
  mode: gui                   # headless is reserved and not run in the MVP

guest:
  image: images/guest.qcow2   # ready image; building from the config is a later key
  cpus: 2
  memory_mb: 512

binding:
  object: drone_body
  rate_hz: 50
  devices:
    - id: imu0
      fields: [angular_velocity]
    - id: airframe0
      fields: [propeller_rpm, orientation]

logger:
  unit: drydock-logger.service
  path: /var/log/drydock/sensors.log
```

A later image-build key (`guest.build`) is deliberately left out until a build exists. When it appears, `guest.image` remains the way to pass an already built file.

## Commands

```text
drydock up sim.yaml
drydock down
```

`up` blocks while the simulator and QEMU are alive, and exits non-zero if no sensor line appears in the log within the timeout. `down` stops Gazebo, the bridge, and QEMU, including after a failed `up`.

## Work plan



### 1. Scaffold

An empty orchestrator, YAML parsing against the schema above, and an example `sim.yaml`. At this step `up` only checks the config and that the paths exist.

Done when a valid config is accepted, and a broken scene or image path produces a clear error.

### 2. Graphical scene

A minimal drone world: a named `drone_body` in the air, with gyroscope, orientation, and propeller fields filled by the scene itself (even by simple scripted motion). The orchestrator opens this world in a Gazebo window. Beside it, a temporary host print of the object state goes to the terminal, still without QEMU.

Done when `sim.yaml` opens a window and the terminal shows values that change with the model.

### 3. Image and devices

QEMU boots the ready `qcow2`. The guest shows `imu0` and `airframe0`. The logger starts itself and writes a file. At this step the devices return zeros or a constant from the backend. virtiofs shares the log directory to the host.

Done when `up`, without a bridge to live Gazebo, already shows a host file of logger lines, and the devices in the guest are read the same way the logger will read them on a board.

This step does not automate image builds. The image is prepared separately and placed at `guest.image`. The build recipe stays a note in the image tree, not a YAML key.

### 4. Bridge

A host process reads the fields from `drone_body` and writes frames to the QEMU backend sockets. The emulated registers match what the driver reads. The zeros from stage 3 become live values.

Done when a turn and a change in propeller speed in the scene show up as the next lines of `sensors.log`.

### 5. One command

`up` starts Gazebo, QEMU, and the bridge in the required order, waits for the first log line, and holds the processes. `down` cleans them up, including a partial start. A timeout or a missing scene object ends in an error and a cleanup.

Done when, from a clean terminal, one `drydock up sim.yaml` produces a simulation window and a log that can be read with no extra commands.

## MVP done when

After `drydock up` on the example drone config:

- a Gazebo window is open on the scene from `scene.path`;
- QEMU has booted `guest.image`, and the logger is a process of that image;
- `sensors.log` on the host keeps gaining lines with the gyroscope, four propeller speeds, and a heading;
- the values in the log change when the state of `drone_body` changes in the scene;
- `drydock down` stops the simulator, the bridge, and the virtual machine.



## After the MVP

1. `mode: headless`: the same world without the graphical client, the same bridge and guest.
2. `guest.build`: build the image from a manifest. The result is still passed into the launch as an image file.
3. A return path: a motor-command device in the guest changes the control of the object in the scene.
4. Several pairs in one YAML.
5. The same image on a board: the same logger and the same device names, a different DTB, no virtiofs.

