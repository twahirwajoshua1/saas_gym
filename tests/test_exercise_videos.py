"""Short exercise clips in the library (decision 0066)."""

import pytest
from django.urls import reverse

from apps.members.services import InvalidDetails
from apps.training import services
from apps.training.models import Exercise

pytestmark = pytest.mark.django_db

MP4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 100


@pytest.fixture(autouse=True)
def video_dir(settings, tmp_path):
    settings.EXERCISE_VIDEOS_DIR = tmp_path / "videos"
    return settings.EXERCISE_VIDEOS_DIR


@pytest.fixture
def platform(make_gym):
    staff = make_gym("Alpha Fitness", "0788000001", "Aline Uwase")
    staff.user.is_staff = True
    staff.user.save(update_fields=["is_staff"])
    return staff


@pytest.fixture
def squat(platform):
    return services.save_exercise(user=platform.user, name="Barbell squat", muscle_group="legs")


def test_a_clip_is_saved_and_served(platform, squat, client):
    services.save_exercise_video(user=platform.user, exercise=squat, data=MP4)
    squat.refresh_from_db()
    assert squat.video_name == f"{squat.public_id}.mp4"
    response = client.get(reverse("memberapp:exercise_video", args=[squat.public_id]))
    assert response.status_code == 200 and response["Content-Type"] == "video/mp4"
    assert b"".join(response.streaming_content) == MP4


def test_only_mp4_is_accepted(platform, squat):
    with pytest.raises(InvalidDetails):
        services.save_exercise_video(user=platform.user, exercise=squat, data=b"<html>not a video")


def test_only_the_platform_adds_videos(make_gym, squat):
    from django.core.exceptions import PermissionDenied

    owner = make_gym("Bravo", "0788000002", "Bosco")
    with pytest.raises(PermissionDenied):
        services.save_exercise_video(user=owner.user, exercise=squat, data=MP4)


def test_a_folder_of_clips_is_matched_by_name(platform, squat, tmp_path):
    services.save_exercise(user=platform.user, name="Push-up", muscle_group="chest")
    folder = tmp_path / "pack"
    folder.mkdir()
    (folder / "barbell_squat.mp4").write_bytes(MP4)
    (folder / "PUSH UP.mp4").write_bytes(MP4)
    (folder / "Unknown move.mp4").write_bytes(MP4)
    attached, unmatched = services.attach_videos_from(user=platform.user, folder=folder)
    assert len(attached) == 2 and unmatched == ["Unknown move.mp4"]
    assert Exercise.objects.exclude(video_name="").count() == 2


def test_removing_a_video(platform, squat, client):
    services.save_exercise_video(user=platform.user, exercise=squat, data=MP4)
    services.remove_exercise_video(user=platform.user, exercise=squat)
    response = client.get(reverse("memberapp:exercise_video", args=[squat.public_id]))
    assert response.status_code == 404
