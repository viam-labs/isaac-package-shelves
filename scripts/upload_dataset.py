# Copied from ~/viam/isaac-arcade/scripts/upload_dataset.py (viam-sdk double-auth workaround, resumable).
"""Upload a Viam dataset JSONL (images + bounding boxes) into a Viam cloud dataset.

    set -a; . .scratch/secrets/viam-dataset-key.env; set +a
    viam_module/.venv/bin/python scripts/upload_dataset.py .scratch/dataset/missiles-v1/train.jsonl \
        --org-id <org> --part-id <part> --dataset-name isaac-arcade-missiles-v1

Each image is uploaded as camera data from --part-id straight into the dataset,
then its boxes are attached. Progress is appended to <jsonl>.uploaded.jsonl
after each step, so a rerun skips finished images instead of duplicating them.

Credentials come from VIAM_API_KEY_ID and VIAM_API_KEY (an organization API key;
location and machine keys cannot create datasets).
"""

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from grpclib import Status
from grpclib.exceptions import GRPCError
from viam.app.viam_client import ViamClient
from viam.rpc.dial import DialOptions, _dial_app


async def connect(api_key: str, api_key_id: str) -> ViamClient:
    # viam-sdk 0.78's ViamClient.create_from_dial_options authenticates twice on one
    # channel (once inside _dial_app, again itself) and app.viam.com rejects the second
    # call with "already authenticated; cannot re-authenticate". Keep the first token.
    options = DialOptions.with_api_key(api_key, api_key_id)
    client = ViamClient()
    client._dial_options = options
    client._channel = await _dial_app("app.viam.com", options)
    client._metadata = client._channel._metadata
    return client


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("jsonl")
    ap.add_argument("--org-id", required=True)
    ap.add_argument("--part-id", required=True)
    ap.add_argument("--dataset-name", required=True)
    ap.add_argument("--component-name", default="wrist-cam")
    # Tags come back as classification labels in dataset exports, so a detection set stays untagged.
    ap.add_argument("--tags", nargs="*", default=[])
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0, help="upload at most this many new images (0 = all)")
    args = ap.parse_args()

    src = Path(args.jsonl)
    entries = [json.loads(line) for line in src.open()]
    progress_path = src.with_name(src.stem + ".uploaded.jsonl")
    uploaded, boxed = {}, set()
    if progress_path.exists():
        for line in progress_path.open():
            p = json.loads(line)
            uploaded[p["image_path"]] = p["binary_data_id"]
            if p.get("boxes_done"):
                boxed.add(p["image_path"])
    todo = [e for e in entries if e["image_path"] not in boxed]
    if args.limit:
        todo = todo[: args.limit]

    client = await connect(os.environ["VIAM_API_KEY"], os.environ["VIAM_API_KEY_ID"])
    data = client.data_client
    try:
        existing = [d for d in await data.list_datasets_by_organization_id(args.org_id) if d.name == args.dataset_name]
        dataset_id = existing[0].id if existing else await data.create_dataset(args.dataset_name, args.org_id)
        print(f"dataset {args.dataset_name} ({dataset_id}): {len(entries)} images in file, "
              f"{len(boxed)} already done, {len(todo)} to go", flush=True)

        progress = progress_path.open("a")
        sem = asyncio.Semaphore(args.concurrency)
        counts = {"images": 0, "boxes": 0}
        t0 = time.monotonic()

        def record(image_path, binary_data_id, boxes_done):
            progress.write(json.dumps({"image_path": image_path, "binary_data_id": binary_data_id,
                                       "boxes_done": boxes_done}) + "\n")
            progress.flush()

        async def retry(fn, *args, **kw):
            for attempt in range(6):
                try:
                    return await fn(*args, **kw)
                except GRPCError as e:
                    if e.status not in (Status.UNAVAILABLE, Status.DEADLINE_EXCEEDED, Status.INTERNAL) or attempt == 5:
                        raise
                    await asyncio.sleep(2 ** attempt)

        async def existing_boxes(binary_data_id):
            # an image whose boxes were cut off part way keeps the ones it got; don't add them twice
            got = await retry(data.binary_data_by_ids, [binary_data_id])
            return {(b.label, round(b.x_min_normalized, 4), round(b.y_min_normalized, 4))
                    for d in got for b in d.metadata.annotations.bboxes}

        failed = []

        async def one(entry):
            try:
                await one_inner(entry)
            except Exception as e:  # noqa: BLE001 - keep going; a re-run picks it up
                failed.append(entry["image_path"])
                print(f"  FAILED {entry['image_path']}: {str(e)[:160]}", flush=True)

        async def one_inner(entry):
            async with sem:
                image_path = entry["image_path"]
                binary_data_id = uploaded.get(image_path)
                have = await existing_boxes(binary_data_id) if binary_data_id else set()
                if binary_data_id is None:
                    now = datetime.now(timezone.utc)  # the upload API requires capture times
                    binary_data_id = await retry(data.binary_data_capture_upload,
                        binary_data=(src.parent / image_path).read_bytes(), part_id=args.part_id,
                        component_type="camera", component_name=args.component_name, method_name="GetImages",
                        file_extension=".jpg", tags=args.tags, dataset_ids=[dataset_id], mime_type="image/jpeg",
                        data_request_times=(now, now))
                    record(image_path, binary_data_id, False)
                for box in entry["bounding_box_annotations"]:
                    if (box["annotation_label"], round(box["x_min_normalized"], 4),
                            round(box["y_min_normalized"], 4)) in have:
                        continue
                    await retry(data.add_bounding_box_to_image_by_id,
                        binary_id=binary_data_id, label=box["annotation_label"],
                        x_min_normalized=box["x_min_normalized"], y_min_normalized=box["y_min_normalized"],
                        x_max_normalized=box["x_max_normalized"], y_max_normalized=box["y_max_normalized"])
                    counts["boxes"] += 1
                record(image_path, binary_data_id, True)
                counts["images"] += 1
                if counts["images"] % 100 == 0:
                    print(f"  {counts['images']}/{len(todo)} images, {counts['boxes']} boxes, "
                          f"{time.monotonic() - t0:.0f}s", flush=True)

        await asyncio.gather(*(one(e) for e in todo))
        progress.close()
        if failed:
            print(f"{len(failed)} images failed; re-run to retry them", flush=True)
        print(f"done: {counts['images']} images, {counts['boxes']} boxes in {time.monotonic() - t0:.0f}s; "
              f"dataset id {dataset_id}", flush=True)
    finally:
        client.close()


if __name__ == "__main__":
    asyncio.run(main())
