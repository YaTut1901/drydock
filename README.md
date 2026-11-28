![Drydock](docs/logo.jpg)

## Goal

Drydock is the dock where an autonomous or semiautonomous vessel is built, fitted, and trialed before it joins the fleet.

A vessel here is a whole machine: a body in the scene, the devices on board, and the program that drives them. In simulation that program uses the same devices it will use on a board. The world around it can be swapped. The vessel keeps its own makeup.

Drydock carries that path from a device description to a running scene: it builds the system the drivers live in, places the vessel in a world, and connects what the body does with what the program reads.

## Tasks

- **A device is described once.** A device package holds everything the chip needs in the scene and in the vessel's system. The same package goes on different vessels.
- **A vessel is described apart from its world.** The vessel config names the body, the devices, the system the drivers run on, and the program. The world it will be placed in comes from the session.
- **The program travels in its own image.** Libraries and the interpreter live in the program image, so simulation and the board start the same image.
- **The scene and the board see the same data.** Motion of the body reaches the program's devices. Commands from the program come back as motion of the body.
- **The dock holds a fleet.** Several vessels in one world, several worlds side by side, start and stop from one place.

## What it is made of

Three things, from the smaller to the larger.

**A device package** is one chip. It carries the scene side, the register map, and the driver for the guest. A sensor reads the state of the body. An actuator takes a write from the program and hands a command to the body. A camera and a microphone use the same kind of package: the frame and the sound travel as a stream, and the registers stay for controlling the chip.

**A vessel** is a body, a set of packages, a guest system, and a program. The guest system exists for the simulation: the drivers come up on it, and the program starts there. On a board the board's own system runs, and the program stays the same.

**A session** is a world and the vessels in it. The world sets the surroundings: ground, water, wind, obstacles. The body comes with the vessel, so the same vessel can be placed in another world, or several times in one.

The specification leads to this trial. The pictures below were taken along that path: a world with the vessel's body, and the readings the guest takes while the body moves.

<p align="center">
  <img src="docs/scene.png" alt="Gazebo world with the drone body" width="720">
</p>

A Gazebo window with the drone's body in the world. The first vessel the example is built for is a drone. A session opens a window like this and places the vessels from the config into it.

<p align="center">
  <img src="docs/sensors-log.png" alt="Gyroscope and propeller readings" width="720">
</p>

The same flight from inside the guest: the gyroscope and the propeller speeds change with the body in the scene. Once a session connects the scene to the board, the vessel's program reads these readings from its devices.

## What works now

Drydock checks packages and builds a vessel image. Starting a session is the next step.

`drydock build` on a device package checks the archive and unpacks it into the cache. A mistake in the device description shows up before the vessel is built.

`drydock build` on a vessel config builds the guest system and puts the finished image in the cache: a kernel and a disk. The build uses Buildroot, the guest architecture is aarch64, and the launch is meant for QEMU. The image contains the package drivers and two drydock services. One creates the devices on the bus so the drivers attach. The other mounts the program image and starts it. The program sees the guest's devices because it runs on the guest kernel.

The same system description is built once and then taken from the cache. A change in the set of devices rebuilds only what depends on them. A change in the program, its arguments, or the launch settings leaves the image as it is.

The example vessel is in `examples/vessel`: a drone with an MPU-6050 gyroscope and an airframe controller.

A package can already describe a camera or audio stream. Attaching such a package to a vessel arrives with the session, when the guest gains a camera and a sound card.

## What comes next

From here the specification has the dock hold running sessions. That is when the scene in the picture above comes alive, and the readings inside the guest follow the body.

**Session.** A session config names the world and the vessels with their places. `drydock up` opens the world in Gazebo and starts one machine per vessel. `drydock down` stops the session. `drydock ps` shows what is running. The first mode is a window on the scene.

**Scene and board.** The package's component in the scene reads the body and gives the guest driver the bytes that driver would read from a chip on a board. A write from the program into an actuator's registers returns to the scene, and the body code carries it out.

**The dock.** A long-running process holds what every session shares: the link between the scene and the devices, and the emulation of the buses. Several sessions can run at once. Stopping one scene leaves the others running.

**Streams.** A camera frame and sound travel apart from the registers. The program takes them the way it would on a board: a frame from a camera, sound from a sound card.

**The program on a board.** The program image built for a vessel starts in simulation and on a board. The guest system built for QEMU stays part of the simulation.

A later step, beyond the current specification, covers other buses, another guest build system, other architectures, a description of the devices on a real board, package signing, and richer register behavior. A logger and other guest services besides the program itself will get their own description too.
