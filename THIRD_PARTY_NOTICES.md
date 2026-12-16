# Third-party notices

## Included in this repository

| Path | Origin | License |
|---|---|---|
| `assets/authored/xarm6_kinematics.json` | Viam's UFACTORY xArm module, [`viam-modules/viam-ufactory-xarm`](https://github.com/viam-modules/viam-ufactory-xarm), file `arm/xarm6_kinematics.json` (unchanged); the kinematic parameters describe UFACTORY's xArm6 | Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>) |
| `packages/fonts/Liberation*.ttf` | Liberation Fonts 2.1.5, [`liberationfonts/liberation-fonts`](https://github.com/liberationfonts/liberation-fonts) (Red Hat; digitized data Google) | SIL Open Font License 1.1, text in `packages/fonts/OFL.txt` |

## Not redistributed: get these from their owners

- **NVIDIA Isaac Sim assets.** This includes the xArm6 and RealSense USDs, the cardboard
  boxes, the materials and the steel shelving. `assets/mirror_list.txt` lists what the
  cell uses. `scripts/mirror_assets.py` downloads the files from NVIDIA's Isaac Sim 6.1
  asset bucket into `assets/mirror/`, which is gitignored. Their use is governed by
  NVIDIA's Isaac Sim license terms.
- **`assets/authored/shelf_parts.usdc`** is cut from NVIDIA's `heavydutysteelshelving_a01`
  asset. It is gitignored. `shelf/extract_parts.py` builds it from your own mirrored copy.
- **UFACTORY CAD and documentation.** This includes the RealSense camera stand (MM0154) and
  the vacuum gripper manual. Download them from UFACTORY. `shelf/build_tool.py` uses the
  stand's STL only if you place it at
  `assets/authored/tool/ufactory_camera_stand_MM0154.stl`, which is gitignored.

This file does not set a license for the rest of the repository.
