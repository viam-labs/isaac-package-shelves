# Third-party notices

## Included in this repository

`assets/authored/tool/fork_xarm850.stl` (the fork tool) is an original design made for this
project, not third-party content.

| Path | Origin | License |
|---|---|---|
| `assets/authored/xarm6_kinematics.json` | Viam's UFACTORY xArm module, [`viam-modules/viam-ufactory-xarm`](https://github.com/viam-modules/viam-ufactory-xarm), file `arm/xarm6_kinematics.json` at commit [`aabe4dc`](https://github.com/viam-modules/viam-ufactory-xarm/blob/aabe4dc365a3a1ac4e6df37934b4603b26543c23/arm/xarm6_kinematics.json) (byte-identical); the kinematic parameters describe UFACTORY's xArm6 | Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>) |
| `packages/fonts/Liberation*.ttf` | Liberation Fonts 2.1.5, [`liberationfonts/liberation-fonts`](https://github.com/liberationfonts/liberation-fonts) (Red Hat; digitized data Google) | SIL Open Font License 1.1, text in `packages/fonts/OFL.txt` |

### Bundled in `apps/mailroom/index.html`

`apps/mailroom/index.html` is the built web app, a single file. It inlines JavaScript from
the production dependencies of `webapp/package.json`, at the versions in
`webapp/package-lock.json`. Tree-shaking may drop parts of some of them.

| Package | Version | License | Project |
|---|---|---|---|
| `react, react-dom, scheduler` | 19.3.0, 19.3.0, 0.28.0 | MIT | <https://github.com/react/react> (https://react.dev) |
| `@viamrobotics/sdk` | 0.76.0 | Apache-2.0 | <https://github.com/viamrobotics/viam-typescript-sdk> |
| `@bufbuild/protobuf` | 1.10.1 | Apache-2.0 AND BSD-3-Clause | <https://github.com/bufbuild/protobuf-es> |
| `@connectrpc/connect, @connectrpc/connect-web` | 1.7.0 | Apache-2.0 | <https://github.com/connectrpc/connect-es> |
| `d3-hierarchy` | 3.1.2 | ISC | <https://github.com/d3/d3-hierarchy> |
| `exponential-backoff` | 3.1.3 | Apache-2.0 | <https://github.com/coveooss/exponential-backoff> |
| `fast-xml-parser` | 5.11.2 | MIT | <https://github.com/NaturalIntelligence/fast-xml-parser> |
| `fast-xml-builder` | 1.3.1 | MIT | <https://github.com/NaturalIntelligence/fast-xml-builder> |
| `strnum` | 2.4.2 | MIT | <https://github.com/NaturalIntelligence/strnum> |
| `anynum` | 1.0.1 | MIT | <https://github.com/NaturalIntelligence/anynum> |
| `is-unsafe` | 2.0.2 | MIT | <https://github.com/NaturalIntelligence/is-unsafe> |
| `path-expression-matcher` | 1.6.2 | MIT | <https://github.com/NaturalIntelligence/path-expression-matcher> |
| `xml-naming` | 0.3.0 | MIT | <https://github.com/NaturalIntelligence/xml-naming> |
| `@nodable/entities` | 3.1.0 | MIT | <https://github.com/nodable/val-parsers> |
| `bsonfy` | 1.0.2 | MIT | <https://www.npmjs.com/package/bsonfy> |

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
