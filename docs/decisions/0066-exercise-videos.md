# 0066: A place for short exercise videos

Date: 2026-12-25
Status: Built, empty until Joshua uploads licensed clips.

- Each exercise in the library can have one short looping MP4 (at most 20 MB), the
  3D-figure clips that exercise libraries sell (MoveKit, Setskit and others; bought
  once, licensed for our use). Never clips copied from other apps or YouTube.
- Files sit on the server's disk in `EXERCISE_VIDEOS_DIR` (default `media/exercise-videos`),
  not in the database or in git. Back the folder up with the database. They hold no
  personal data, so serving them is simple and cached.
- Platform → Exercises takes one clip at a time; for a whole pack:
  `python manage.py attach_exercise_videos <folder>` matches each file to the exercise
  with the same name (capitals, spaces, dashes and underscores ignored) and lists
  files it could not match.
- Members see the clip playing, without sound, when they open an exercise.
- Before buying a pack: check its licence allows use by many gyms on one platform.
