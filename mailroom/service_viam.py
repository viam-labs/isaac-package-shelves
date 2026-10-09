"""`build-on-viam-remote:package-shelf:mailroom`, a generic service wrapping MailroomCore.

Attributes (all optional):
  arm, gripper, motion, camera   dependency names (default arm, gripper, motion, wrist-cam)
  labels_vision, packages_vision vision services; without `labels` a placeholder localiser runs
  shelf                          the shelf to sweep (default shelf-a)
  levels                         default levels (default [3, 4, 5]); `start {levels}` overrides
  standoff_mm                    close-view distance for reading (default 150)
  ground_truth                   GROUND-TRUTH MODE, opt-in: ["perception"] or
                                 ["perception", "reader"] - candidates (and label text) from
                                 the stocker's manifest instead of the models and OCR, to prove
                                 the rest of the pipeline. Adds `stocker` as a dependency.
  stocker                        the stocker service name, ground-truth mode only (default stocker)

Without `ground_truth` its dependencies are only robot hardware and perception, never the
sim's ground truth (tests/test_service.py). Shelf geometry comes from the frame system through the module's
parent connection.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from typing import Any, ClassVar, Dict, List, Mapping, Optional, Sequence, Tuple

from typing_extensions import Self
from viam.components.arm import Arm
from viam.components.camera import Camera
from viam.components.gripper import Gripper
from viam.proto.app.robot import ServiceConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import Generic
from viam.services.motion import Motion
from viam.services.vision import Vision
from viam.utils import ValueTypes, struct_to_dict

from . import viam_io as io
from .service import MailroomCore
from .tree import Config

DEFAULTS = {"arm": "arm", "gripper": "gripper", "motion": "motion", "camera": io.CAM}
CORES: Dict[str, MailroomCore] = {}   # same module, same process: mailroom-view reads the core directly


GT_PARTS = ("perception", "reader")


def ground_truth_parts(attrs: Dict[str, Any]) -> List[str]:
    parts = [str(x) for x in (attrs.get("ground_truth") or [])]
    bad = [x for x in parts if x not in GT_PARTS]
    if bad:
        raise ValueError(f"ground_truth: unknown {bad}; use {list(GT_PARTS)}")
    if "reader" in parts and "perception" not in parts:
        raise ValueError("ground_truth: 'reader' needs 'perception' too")
    return parts


def required_deps(attrs: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    req = [str(attrs.get(k, v)) for k, v in DEFAULTS.items()]
    if ground_truth_parts(attrs):
        req.append(str(attrs.get("stocker", "stocker")))
    if attrs.get("inspect"):
        req.append(str(attrs["inspect"].get("camera", "inspect-cam")))
    opt = [str(attrs[k]) for k in ("labels_vision", "packages_vision") if attrs.get(k)]
    return req, opt


class Mailroom(Generic, EasyResource):
    MODEL: ClassVar[Model] = Model(ModelFamily("build-on-viam-remote", "package-shelf"), "mailroom")
    MODULE: ClassVar[Optional[object]] = None     # set by module/main.py: its `parent` client

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.core: Optional[MailroomCore] = None
        self.deps: Dict[str, Any] = {}
        self.attrs: Dict[str, Any] = {}
        self._decks: Optional[List[io.Deck]] = None

    @classmethod
    def new(cls, config: ServiceConfig, dependencies: Mapping[ResourceName, ResourceBase]) -> Self:
        instance = super().new(config, dependencies)   # EasyResource.new skips reconfigure for services
        instance.reconfigure(config, dependencies)
        return instance

    @classmethod
    def validate_config(cls, config: ServiceConfig) -> Tuple[Sequence[str], Sequence[str]]:
        return required_deps(struct_to_dict(config.attributes))

    def reconfigure(self, config: ServiceConfig, dependencies: Mapping[ResourceName, ResourceBase]) -> None:
        a = self.attrs = struct_to_dict(config.attributes)
        g = lambda kind, key: dependencies[kind.get_resource_name(str(a.get(key, DEFAULTS[key])))]  # noqa: E731
        opt = lambda key: dependencies.get(Vision.get_resource_name(str(a[key]))) if a.get(key) else None  # noqa: E731
        self.deps = {"arm": g(Arm, "arm"), "gripper": g(Gripper, "gripper"),
                     "motion": g(Motion, "motion"), "camera": g(Camera, "camera"),
                     "labels": opt("labels_vision"), "packages": opt("packages_vision")}
        ins = a.get("inspect")
        self.station = None
        if ins:     # pick-and-turn: the inspection station, its camera a dependency
            self.deps["inspect_cam"] = dependencies[Camera.get_resource_name(str(ins.get("camera", "inspect-cam")))]
            self.station = io.Station(tuple(ins["spot_mm"]), tuple(ins["camera_eye_mm"]),
                                      tuple(ins["camera_target_mm"]))
        self.gt = ground_truth_parts(a)
        if self.gt:
            self.deps["stocker"] = dependencies[Generic.get_resource_name(str(a.get("stocker", "stocker")))]
        self._decks = None
        if self.core is None:
            data = Path(os.environ.get("VIAM_MODULE_DATA", Path.home() / ".pkgshelf")) / "mailroom"
            self.core = MailroomCore(self._ports, self._viewpoints, data,
                                     config=Config(standoff_mm=float(a.get("standoff_mm", 150.0))))
        elif self.core.task is not None and not self.core.task.done():
            # the running sweep holds the old clients: abort it (awaited off the sync path)
            asyncio.get_event_loop().create_task(self.core.stop({}, "reconfigured"))
        self.core.ground_truth = list(self.gt)
        CORES[self.name] = self.core

    def _ports(self) -> Dict[str, Any]:
        d = self.deps
        mover = io.Mover(d["motion"], d["arm"], self._decks or [])
        perception, reader = io.Perception(self._decks or [], d["labels"], d["packages"]), io.Reader(d["labels"])
        if self.gt:      # GROUND-TRUTH MODE (opt-in): imported only here
            from . import ground_truth as gt
            perception = gt.GroundTruthPerception(gt.Manifest(d["stocker"]), self._decks or [])
            if "reader" in self.gt:
                reader = gt.GroundTruthReader(perception)
        out = dict(mover=mover, camera=io.Camera(d["camera"], mover), perception=perception,
                   reader=reader, gripper=io.Gripper(d["gripper"]))
        if self.station is not None:
            out["handler"] = io.Handler(d["motion"], d["gripper"], d["inspect_cam"], mover,
                                        self._decks or [], self.station)
        return out

    async def _viewpoints(self, levels: Optional[List[int]]):
        if self._decks is None:
            parent = getattr(self.MODULE, "parent", None)
            if parent is None:
                raise RuntimeError("no parent connection: shelf geometry needs the frame system")
            for attempt in range(10):          # the frame system fills in after the module starts
                try:
                    self._decks = await io.decks(parent, str(self.attrs.get("shelf", "shelf-a")))
                    if self._decks:
                        break
                except Exception:  # noqa: BLE001
                    pass
                await asyncio.sleep(2.0)
            if not self._decks:
                raise RuntimeError("no shelf levels found in the frame system")
        return io.viewpoints(self._decks, levels or self.attrs.get("levels", [3, 4, 5]))

    async def do_command(self, command: Mapping[str, ValueTypes], *, timeout: Optional[float] = None,
                         **kwargs) -> Mapping[str, ValueTypes]:
        return await self.core.do_command(dict(command))

    async def close(self) -> None:
        if self.core is not None:
            await self.core.close("closed")


class MailroomView(Camera, EasyResource):
    """`build-on-viam-remote:package-shelf:mailroom-view`: the frame the mailroom tree last
    used, annotated by the service (mailroom/annotate.py) with what it found and read, and
    stamped with its age. A normal camera: it streams in the Viam app and the web app.

    Attributes: mailroom (the mailroom service's name, default "mailroom")."""

    MODEL: ClassVar[Model] = Model(ModelFamily("build-on-viam-remote", "package-shelf"), "mailroom-view")

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self.source = "mailroom"
        self._cache = (None, b"")

    @classmethod
    def new(cls, config, dependencies) -> Self:
        instance = super().new(config, dependencies)
        instance.reconfigure(config, dependencies)
        return instance

    @classmethod
    def validate_config(cls, config) -> Tuple[Sequence[str], Sequence[str]]:
        return [str(struct_to_dict(config.attributes).get("mailroom", "mailroom"))], []

    def reconfigure(self, config, dependencies) -> None:
        self.source = str(struct_to_dict(config.attributes).get("mailroom", "mailroom"))

    def _jpeg(self) -> bytes:
        import time as _t
        from . import annotate
        core = CORES.get(self.source)
        if core is None or core.view is None:
            key = ("empty", int(_t.time() // 5))
            if self._cache[0] != key:
                self._cache = (key, annotate.jpeg(annotate.placeholder("mailroom-view: no sweep yet - press Sweep")))
            return self._cache[1]
        age = _t.time() - core.view_t
        key = (core.view_seq, int(age))
        if self._cache[0] != key:          # the stream polls often; redraw once a second at most
            self._cache = (key, annotate.jpeg(annotate.stamp_age(core.view, age)))
        return self._cache[1]

    async def get_images(self, *, filter_source_names=None, extra=None, timeout=None, **kwargs):
        from viam.media.video import CameraMimeType, NamedImage
        from viam.proto.common import ResponseMetadata
        data = await asyncio.to_thread(self._jpeg)
        return [NamedImage(self.name, data, CameraMimeType.JPEG)], ResponseMetadata()

    async def get_point_cloud(self, *, extra=None, timeout=None, **kwargs):
        raise NotImplementedError("mailroom-view has no point cloud")

    async def get_properties(self, *, timeout=None, **kwargs):
        return Camera.Properties(supports_pcd=False)
