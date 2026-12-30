# Bike ADAS annotation kit

Start here. This batch was built from Bike_ADAS_Vlog_Pilot.zip. It contains 405 sampled JPEGs and 135 short MP4s. It uses the pilot's existing split: seven rides for development (train) and three for held-out testing (test), with no shared creator. Keep the original video and any excerpt from the same ride in the same split. Use grouped validation inside train during development; reserve test for the final evaluation. This is a pilot, so class and risk coverage must be checked before making claims.

Extract the ZIP into the project's data directory. It creates data/vlog_annotations/. Keep the media out of Git. The working label sheets are blank. A separate training-only starter file contains 12 draft risk labels based on visual frame sequences, to be reviewed against the full clips before use. There are no accepted labels yet.

## 1. Object detection: one JPEG at a time

- Begin with 30 images spread across the training rides, including low traffic, crowded frames and low light. Use a bounding-box annotation tool that exports YOLO detection labels. Use the zero-based class order in classes.txt: person, bicycle, car, motorcycle, bus, truck. Keep image filenames unchanged.
- Draw tight boxes around visible portions of road users and vehicles. Include visible pedestrians, cyclists or riders as person when separately identifiable; box their bicycle or motorcycle separately if visible. Exclude the camera bike, mirrors and reflections. Mark an image as exclude if a cut, blur or obstruction makes it unsuitable, or if an ambiguous in-scope object cannot be handled consistently. If uncertain about a class, flag it for review rather than guessing.
- Record frame_review as labeled, background, or exclude in frame_review_train.csv or frame_review_test.csv. An explicitly reviewed frame without target objects is background; a blank row is pending. YOLO text labels use one line per object: class_id x_center y_center width height, normalized to each image's dimensions. Save labels under labels/train/ or labels/test/, preserving the ride subdirectory and image basename; use an empty text file only for reviewed background imagery. If your tool omits files for empty images, the review CSV still distinguishes reviewed backgrounds from pending images. Any exclusions must also be removed from the final training image list.
- frame_index.csv links each JPEG to the exact frame ordinal and elapsed timestamp in the pilot MP4. The approximate YouTube timestamp adds the source excerpt's start offset.

## 2. Visual risk: one short window at a time

- Open clips under risk_clips/train/ or risk_clips/test/. Each filename matches window_id in the corresponding risk_labels CSV. Watch the whole window; judge the scene at the end of the window based on cues observable within it. Do not look ahead in the source video.
- Enter one risk_label (low, caution, high, unrateable), a short visible_cue, and a reviewer identifier. The guide in risk_rubric.md defines the four choices. Leave a row blank until reviewed.
- Start with the 12 proposed entries in risk_draft_examples_train.csv. Watch the full clips and move only the labels you agree with into risk_labels_train.csv, with your reviewer ID. The draft file is for calibration and should not be used directly for training. Have a second reviewer independently label a few, compare disagreements, and refine the rubric before expanding. Keep the same rubric when labeling the held-out rides. The windows are short video excerpts; labels aren't tied to the downsampled JPEGs alone.
- Check class/risk counts by ride. If a class or high-risk situation is rare or absent, report that limitation and add separately sourced rides if needed. Don't duplicate near-identical clips or move test rides into train to improve metrics. Keep fresh Pi capture outside these two splits.

## Reproduce the batch

The bundled prepare_dataset.py needs Python 3.10+ and ffmpeg/ffprobe on PATH. To regenerate a fresh batch from the extracted pilot, run from the project root:

    python data/vlog_annotations/prepare_dataset.py data/vlog_pilot data/vlog_annotations_rebuilt

The script refuses to overwrite an existing output directory. It generates the frame and window artifacts and blank review tables; this README and risk_rubric.md document the labeling procedure. Source attribution is retained. The JPEGs are sampled from the credited pilot excerpts; the risk MP4s are shortened, muted, and resized/transcoded for review.
