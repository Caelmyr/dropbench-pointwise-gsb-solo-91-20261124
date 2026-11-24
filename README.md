# DropBench

DropBench is a local workbench for side-view photographs of a single static droplet resting on a solid coupon. It displays hand-marked left and right apparent contact angles, the visible silhouette and physical profile measurements in a shared photograph. Use the bundled synthetic sample to try the full workflow.

## Run locally

```bash
./start.sh
```

Open http://127.0.0.1:19894. Set `DROPBENCH_PORT` to change the listener. Run `./start.sh stop` to remove the container and retain the named volume. Python 3.11 and 3.12 versions of the locked dependencies are supported.

## Read a photograph

1. Open the synthetic droplet or import an opaque PNG or JPEG side photograph, ideally with a bright backlight and a reference span on the specimen plane.
2. Select a region around the droplet. Mark the two ends of the solid surface reference and enter the actual distance between them in millimeters.
3. Adjust the silhouette threshold. The workbench identifies the largest dark connected region on the upper side of the surface. Look at the outline and width profile while adjusting the cutoff, especially when the region clips the droplet.
4. For each apparent angle, use the contact position as the first mark and select a nearby point in the direction of the droplet edge as the second. The result gives the angle of that hand-marked line relative to the surface, measured inward. The reported footprint is the separation of the two valid contact marks along the surface.
5. When glare hides the last few rows above the surface, use the suggested tangents instead. Each side is fitted only from its own half of the visible outline above the surface; the reflection below the surface is never used. The fit starts as low as the edge is seen, is held to a short stretch of visible edge, needs at least three supporting source pixels with a minimum vertical spread, and is rejected as too steep when a handful of isolated noise pixels are all it has. A side without enough support stays empty — it never falls back to an older number or to the other side. Adopt one side with **Use** or both with **Use suggestions**; an adopted tangent then supplies that side's angle in the table and snapshots, replacing hand marks for that side only.
6. Click a supporting edge point on the original photo to see which source pixels hold up that side's line. The extrapolated contact is reported separately and is not counted as a seen edge point.
7. Switch off measurement marks to check the photo; click anywhere in the view to read exact source pixel coordinates, brightness and height relative to the marked surface. A click near a measurement mark also identifies the associated angle.
8. Save the setup for further adjustments or save an inspection snapshot to reopen later. Each snapshot includes an angle and profile CSV and a marked full-size PNG. The source PNG remains available for comparison.

The photo preparation workspace can turn alignment, reference, or finishing output into a new measurement sample. It preserves the source preparation project and result IDs.

The maximum supported source is 4 million pixels, 4096 per side, and 14 MiB encoded. EXIF orientation is applied on import. All point and crop coordinates refer to the displayed orientation. Use an approximately fronto-parallel photograph and put the surface reference in the drop's measurement plane. Measurements are planar projections, and a hand-marked angle depends on which two points the operator uses. The workbench handles one dominant silhouette and excludes dark pixels on the reflection side from silhouette measurements. A suggested tangent is a short-range fit to the seen edge, not a fit of the whole cap; if fewer than three of an adopted side's supporting points survive at a new cutoff, that side is withheld rather than measured.
