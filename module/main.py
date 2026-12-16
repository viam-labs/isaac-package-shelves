"""build-on-viam-remote:package-shelf - the stocker service for the Isaac package-shelf cell,
and the mailroom service (mailroom/service_viam.py), which only registers here: it lives in
the linted mailroom/ package and never touches the stocker.

Model `build-on-viam-remote:package-shelf:stocker` (generic service). Depends on the erh:isaac-sim
world component named by its `world` attribute and drives it through DoCommand.

Attributes:
  world (string, required)     - the erh:isaac-sim:world component
  restock_on_start (int|null)  - seed to restock with once the world is up (null: don't)
  count (int, default 12)      - packages per restock
  wear (float, default 1.0)    - how worn packages are: 0 pristine, 1 the full range of
                                 dirty, torn, taped and over-stickered, >1 harsher

DoCommand:
  {"command": "restock", "seed": 7, "count": 12, "shelves": ["shelf-a"], "wear": 1.0,
                   "layout": "tidy" | "clutter",
                   "levels": [3, 4], "kinds": ["carton"], "sideways": false}   (tidy only;
                   test-setup filters, defaults keep the seeded layout; refused while a
                   people timeline runs)
      clutter: any yaw, tilted / on a side, packed tight, stacked 2-3 high, flat mail heaped
      -> the manifest: per package its recipient (from its label), shelf, level, planned
         and settled pose. Ground truth for scoring a reader; never an input to one.
  {"command": "manifest"}   -> the last restock's manifest
  {"command": "obstacles"}  -> placed packages as world boxes, for a motion WorldState
  {"command": "clear"}      -> park every package off the shelves (refused while a people
                               timeline runs)
  People (packages/people.py; ground truth for the shelf monitor, never an input to it):
  {"command": "put", "slot"?, "shelves"?, "levels"?, "seed"?}  -> one carton dressed and put on a free spot
                                                                 (an error for a slot already placed)
  {"command": "take", "slot"?}                                  -> one placed package parked (picked up)
  {"command": "move", "slot"?, "shelves"?, "levels"?}           -> one placed package moved elsewhere
  {"command": "people", "seed", "actions", "fill", "mix"?, "lookalike_p"?, "gap_s"?: [lo, hi]}
      -> starts a timeline in the background; {"command": "people_status"} -> running,
         stopped, error, events, placed. A timeline ends with an error in people_status after
         people.MAX_SKIPS skipped attempts in a row (nothing fits / nothing placed).
  {"command": "people_stop"}  -> a running timeline ends after its current action
  {"command": "people_reset"} -> park everything, forget what people placed
  Unknown shelf names or levels are an error. People replies drop None values (a protobuf
  Struct would turn them into 0): a missing settled_mm / sim_time means unknown.
"""

import asyncio
import sys
from pathlib import Path
from typing import Any, ClassVar, Dict, Mapping, Optional, Sequence, Tuple

from typing_extensions import Self
from viam.components.generic import Generic as GenericComponent
from viam.module.module import Module
from viam.proto.app.robot import ServiceConfig
from viam.proto.common import ResourceName
from viam.resource.base import ResourceBase
from viam.resource.easy_resource import EasyResource
from viam.resource.types import Model, ModelFamily
from viam.services.generic import Generic
from viam.utils import ValueTypes, struct_to_dict

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "packages"))
import stocker  # noqa: E402
import people  # noqa: E402
import random  # noqa: E402


class Stocker(Generic, EasyResource):
    MODEL: ClassVar[Model] = Model(ModelFamily("build-on-viam-remote", "package-shelf"), "stocker")

    def __init__(self, name: str) -> None:
        super().__init__(name)
        self._world: Optional[GenericComponent] = None
        self._count = 12
        self._last: Optional[Dict[str, Any]] = None
        self._wear = 1.0
        self._lock = asyncio.Lock()
        self._people: Optional[people.People] = None
        self._people_task: Optional[asyncio.Task] = None
        self._people_rng = random.Random(0)
        self._people_err = ""

    @classmethod
    def new(cls, config: ServiceConfig, dependencies: Mapping[ResourceName, ResourceBase]) -> Self:
        # EasyResource.new does not call reconfigure for services
        instance = super().new(config, dependencies)
        instance.reconfigure(config, dependencies)
        return instance

    @classmethod
    def validate_config(cls, config: ServiceConfig) -> Tuple[Sequence[str], Sequence[str]]:
        attrs = struct_to_dict(config.attributes)
        world = attrs.get("world")
        if not world:
            raise ValueError("stocker needs 'world': the erh:isaac-sim:world component")
        return [str(world)], []

    def reconfigure(self, config: ServiceConfig, dependencies: Mapping[ResourceName, ResourceBase]) -> None:
        attrs = struct_to_dict(config.attributes)
        self._world = dependencies[GenericComponent.get_resource_name(str(attrs["world"]))]
        self._count = int(attrs.get("count", 12))
        # how hard packages are worn: 0 pristine .. 1 (default) the full range, >1 harsher
        self._wear = float(attrs.get("wear", 1.0))
        seed = attrs.get("restock_on_start")
        if seed is not None:
            asyncio.get_event_loop().create_task(self._restock_on_start(int(seed)))

    async def _restock_on_start(self, seed: int) -> None:
        for _ in range(60):  # the world boots Isaac; wait for it to play
            try:
                status = await self._world.do_command({"command": "status"})
                if status.get("booted") and status.get("playing"):
                    break
            except Exception:  # noqa: BLE001
                pass
            await asyncio.sleep(5)
        try:
            await self._restock(seed, self._count, None)
        except Exception:  # noqa: BLE001
            self.logger.exception("restock on start failed")

    async def _restock(self, seed, count, shelves, wear=None, layout="tidy", levels=None,
                       kinds=None, sideways=True, masses="pool", turn_p=None, away_p=0.0):
        async with self._lock:
            self._last = await stocker.restock(self._world.do_command, seed, count, shelves,
                                               wear_scale=self._wear if wear is None else wear,
                                               layout=layout, levels=levels, kinds=kinds,
                                               sideways=sideways, masses=masses, turn_p=turn_p,
                                               away_p=away_p)
            self.logger.info("restock %s: %d packages, all_ok=%s", self._last["restock_id"],
                             self._last["count"], self._last["all_ok"])
            pp = self._pp()
            pp.reset()
            pp.adopt(self._last)
            return self._last

    def _pp(self) -> "people.People":
        if self._people is None:
            self._people = people.People()
        return self._people

    async def _people_cmd(self, cmd: str, c: Mapping[str, Any]) -> Dict[str, Any]:
        do = self._world.do_command
        pp = self._pp()
        shelves = [str(x) for x in c.get("shelves") or []] or None
        levels = [int(x) for x in c.get("levels") or []] or None
        if c.get("seed") is not None:
            self._people_rng = random.Random(int(c["seed"]))
        running = bool(self._people_task and not self._people_task.done())
        if cmd == "people_status":
            return people.drop_none({"running": running, "stopped": pp.stopped, "error": self._people_err,
                                     "events": pp.events, "placed": pp.placed})
        if cmd == "people_stop":
            pp.stop()       # no lock: the running timeline holds it; it checks the flag each step
            return {"ok": True, "was_running": running}
        if running:
            return {"ok": False, "reason": "a people timeline is running"}
        if cmd in ("put", "move", "people"):
            pp.validate(shelves, levels)
        if cmd == "people_reset":
            pp.reset()
            await self.do_command({"command": "clear"})
            await pp._person(do, None)
            return {"ok": True}
        async with self._lock:
            if cmd == "put":
                return people.drop_none(await pp.put(do, self._people_rng, c.get("slot"), shelves, levels))
            if cmd == "take":
                return people.drop_none(await pp.take(do, self._people_rng, c.get("slot")))
            if cmd == "move":
                return people.drop_none(await pp.move(do, self._people_rng, c.get("slot"), shelves, levels))
        if cmd == "people":
            gap = c.get("gap_s") or [8.0, 20.0]
            mix = {str(k): float(v) for k, v in (c.get("mix") or {}).items()} or None
            self._people_err = ""
            pp._stop.clear()        # here, not in the task: a people_stop before it starts still holds

            async def _run():
                try:
                    async with self._lock:
                        await pp.timeline(do, int(c.get("seed", 0)), int(c.get("actions", 20)), mix,
                                          float(c.get("lookalike_p", 0.15)), (float(gap[0]), float(gap[1])),
                                          int(c.get("fill", 0)), shelves,
                                          same_unit_p=float(c.get("same_unit_p", 0.0)), clear_stop=False)
                except Exception as e:  # noqa: BLE001 - reported through people_status
                    self._people_err = f"{type(e).__name__}: {e}"
                    self.logger.exception("people timeline failed")
            self._people_task = asyncio.create_task(_run())
            return {"ok": True, "started": True}
        raise ValueError(cmd)

    async def do_command(self, command: Mapping[str, ValueTypes], *, timeout: Optional[float] = None,
                         **kwargs) -> Mapping[str, ValueTypes]:
        cmd = str(command.get("command", ""))
        if cmd == "restock":
            if self._people_task and not self._people_task.done():
                return {"ok": False, "reason": "a people timeline is running (people_stop first)"}
            shelves = command.get("shelves")
            return await self._restock(int(command.get("seed", 0)),
                                       int(command.get("count", self._count)),
                                       [str(s) for s in shelves] if shelves else None,
                                       float(command.get("wear", self._wear)),
                                       str(command.get("layout", "tidy")),
                                       [int(l) for l in command.get("levels") or []] or None,
                                       [str(k) for k in command.get("kinds") or []] or None,
                                       bool(command.get("sideways", True)),
                                       str(command.get("masses", "pool")),
                                       float(command["turn_p"]) if command.get("turn_p") is not None else None,
                                       float(command.get("away_p", 0.0)))
        if cmd == "manifest":
            return self._last or {"packages": []}
        if cmd == "obstacles":
            return {"obstacles": stocker.obstacle_boxes(self._last) if self._last else []}
        if cmd == "clear":
            if self._people_task and not self._people_task.done():
                return {"ok": False, "reason": "a people timeline is running (people_stop first)"}
            async with self._lock:
                pool = stocker.load_pool()
                parks = stocker.park_positions(pool)
                await self._world.do_command({"command": "place_props", "props": [
                    {"name": n, "position_mm": p, "yaw_deg": 0.0, "upright": True} for n, p in parks.items()]})
                self._last = None
                self._pp().placed.clear()
                return {"cleared": len(parks)}
        if cmd in ("put", "take", "move", "people", "people_status", "people_stop", "people_reset"):
            return await self._people_cmd(cmd, command)
        raise ValueError(f"unknown command {cmd!r}; supported: restock, manifest, obstacles, clear, "
                         "put, take, move, people, people_status, people_stop, people_reset")


async def main() -> None:
    # As Module.run_from_registry, keeping the module so the mailroom service can reach the
    # frame system through its parent connection.
    sys.path.insert(0, str(REPO))
    from mailroom.service_viam import Mailroom   # registers the mailroom model
    from viam.resource.registry import Registry

    module = Module.from_args()
    Mailroom.MODULE = module
    for key in Registry.REGISTERED_RESOURCE_CREATORS().keys():
        module.add_model_from_registry(*key.split("/"))
    await module.start()


if __name__ == "__main__":
    asyncio.run(main())
