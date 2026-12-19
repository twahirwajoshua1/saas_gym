"""Community, stage 2: posts, links, pictures, feeds, likes, follows, saves, deleting."""

import io

import pytest
from django.core.exceptions import PermissionDenied
from django.urls import reverse
from PIL import Image

from apps.community import images, posts
from apps.community import services as community
from apps.community.links import parse_link
from apps.community.models import Like, Post, Profile
from apps.members.services import InvalidDetails
from tests.community_support import (
    TEEN,
    coach_of,
    community_gym,
    into_community,
    member_of,
    url,
)

pytestmark = pytest.mark.django_db


@pytest.fixture
def alpha(make_gym):
    return community_gym(make_gym)


@pytest.fixture
def bravo(make_gym):
    return community_gym(make_gym, "Bravo Fitness", "0788000002")


@pytest.fixture
def grace(alpha, client):
    member = member_of(alpha, "0788111111")
    into_community(client, member, "grace")
    return member


def profile_of(name) -> Profile:
    return Profile.objects.get(username=name)


def share(profile, text="Squat deep", **extra):
    values = {"kind": "tip", "topic": "training", "text": text} | extra
    return posts.create_post(profile, **values)


def jpeg(size=(40, 30), exif=False) -> bytes:
    picture = Image.new("RGB", size, (200, 30, 30))
    out = io.BytesIO()
    if exif:
        tags = Image.Exif()
        tags[0x010F] = "SecretCameraMaker"
        tags[0x0112] = 1
        picture.save(out, format="JPEG", exif=tags)
    else:
        picture.save(out, format="JPEG")
    return out.getvalue()


# --- Links ---


@pytest.mark.parametrize(
    ("link", "kind"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=3", "youtube"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc", "youtube"),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", "youtube"),
        ("https://www.instagram.com/p/CxAbc12_-/?igsh=zzz", "instagram"),
        ("https://www.instagram.com/reel/CxAbc12_-/", "instagram"),
        ("https://www.facebook.com/somepage/videos/123456789012/", "facebook"),
        ("https://fb.watch/abCdE12/", "facebook"),
        ("https://www.threads.net/@someone/post/CxAbc12_-", "threads"),
        ("https://www.tiktok.com/@someone/video/7234567890123456789", "tiktok"),
    ],
)
def test_each_kind_of_link_is_recognised(link, kind):
    found = parse_link(link)
    assert found.kind == kind and found.url.startswith("https://")
    assert "si=" not in found.url and "igsh" not in found.url  # tracking is dropped


@pytest.mark.parametrize(
    "link",
    [
        "http://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://evil.example.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com.evil.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/watch",
        "https://user:pw@www.youtube.com/watch?v=dQw4w9WgXcQ",
        "javascript:alert(1)",
        "https://www.instagram.com/someone/",
        "https://www.tiktok.com/@someone",
        "not a link",
        "https://www.youtube.com/watch?v=" + "a" * 400,
    ],
)
def test_a_link_that_does_not_match_is_refused(link):
    with pytest.raises(InvalidDetails):
        parse_link(link)


def test_a_post_with_a_video_link_shows_the_player_and_the_open_button(grace, client):
    share(profile_of("grace"), text="", link_url="https://youtu.be/dQw4w9WgXcQ")

    page = client.get(url("home", grace)).content.decode()

    assert "youtube-nocookie.com/embed/dQw4w9WgXcQ" in page
    assert "Open in YouTube" in page
    assert "This post could not be shown here." in page  # the fallback line, shown only if needed
    assert "Only film people who agreed to be filmed." in page


def test_instagram_and_tiktok_use_their_own_markup(grace, client):
    me = profile_of("grace")
    share(me, text="", link_url="https://www.instagram.com/reel/CxAbc12_-/")
    share(me, text="", link_url="https://www.tiktok.com/@someone/video/7234567890123456789")

    page = client.get(url("home", grace)).content.decode()

    assert 'class="instagram-media"' in page and 'class="tiktok-embed"' in page
    assert "instagram.com/embed.js" in page and "tiktok.com/embed.js" in page
    assert "Open in Instagram" in page and "Open in TikTok" in page


def test_no_outside_script_is_loaded_when_the_page_shows_no_such_post(grace, client):
    share(profile_of("grace"), text="Plain words")

    page = client.get(url("home", grace)).content.decode()

    assert "embed.js" not in page


# --- Pictures ---


def test_a_picture_over_400_kb_is_refused():
    with pytest.raises(InvalidDetails) as stop:
        images.clean_photo(b"x" * (400 * 1024 + 1))
    assert stop.value.reason == "too_big"


def test_something_that_is_not_a_picture_is_refused():
    with pytest.raises(InvalidDetails) as stop:
        images.clean_photo(b"this is not a picture")
    assert stop.value.reason == "not_a_picture"


def test_an_uploaded_picture_is_re_encoded_and_loses_its_hidden_details():
    original = jpeg(exif=True)
    assert b"SecretCameraMaker" in original

    clean = images.clean_photo(original)

    assert b"SecretCameraMaker" not in clean
    assert len(Image.open(io.BytesIO(clean)).getexif()) == 0


def test_a_post_picture_is_stored_cleaned_and_served_only_inside_the_community(
    grace, client, alpha
):
    made = share(profile_of("grace"), photo=jpeg(exif=True))
    assert b"SecretCameraMaker" not in bytes(made.photo)

    mine = client.get(url("post_photo", grace, made.public_id))

    other = reverse("community:m_post_photo", args=["x" * 40, made.public_id])
    assert mine.status_code == 200 and mine["Content-Type"] == "image/jpeg"
    assert client.get(other).status_code == 404


# --- Sharing ---


def test_an_empty_post_is_refused(grace):
    with pytest.raises(InvalidDetails) as stop:
        share(profile_of("grace"), text="  ")
    assert stop.value.reason == "empty"


def test_a_post_over_2000_characters_is_refused(grace):
    with pytest.raises(InvalidDetails) as stop:
        share(profile_of("grace"), text="x" * 2001)
    assert stop.value.reason == "too_long"


def test_only_the_three_plain_kinds_can_be_shared_this_way(grace):
    for kind in ("challenge", "entry", "meetup", "nonsense"):
        with pytest.raises(InvalidDetails):
            share(profile_of("grace"), kind=kind)


def test_a_post_can_be_made_through_the_page(grace, client):
    client.post(
        url("post_new", grace),
        {"kind": "tip", "topic": "recovery", "text": "Sleep is training too."},
    )

    post = Post.objects.get()
    assert post.text == "Sleep is training too." and post.topic == "recovery"
    assert "Sleep is training too." in client.get(url("home", grace)).content.decode()


def test_a_post_has_no_gym_on_it_anywhere(grace, client):
    share(profile_of("grace"))

    assert not [f for f in Post._meta.get_fields() if "gym" in f.name]
    page = client.get(url("home", grace)).content.decode()
    assert "Squat deep" in page and "Alpha Fitness" not in page


def test_the_health_notice_is_on_nutrition_and_health_posts_only(grace, client):
    me = profile_of("grace")
    share(me, text="Eat protein", topic="nutrition")
    share(me, text="Check your heart", topic="health")
    share(me, text="Lift heavy", topic="training")

    page = client.get(url("home", grace)).content.decode()

    assert page.count("General guidance, not medical advice.") == 2


def test_a_coach_post_carries_the_coach_label(alpha, add_staff, sign_in):
    trainer = coach_of(add_staff, alpha, "0788333333")
    client = sign_in(trainer)
    client.get(reverse("community:s_home"))
    client.post(reverse("community:s_welcome"), {"username": "coach_eric"})
    share(profile_of("coach_eric"), text="Warm up first")

    page = client.get(reverse("community:s_home")).content.decode()

    assert "Warm up first" in page and "Coach" in page


# --- Likes, follows, saves ---


def test_a_person_can_like_a_post_once(grace, client):
    made = share(profile_of("grace"))
    like = reverse("community:m_post_like", args=[grace.card_token, made.public_id])

    client.post(like, {"on": "1"})
    client.post(like, {"on": "1"})

    assert Like.objects.filter(post=made).count() == 1
    client.post(like, {"on": "0"})
    assert Like.objects.filter(post=made).count() == 0


def test_like_counts_are_visible_to_everyone(alpha, grace, client):
    made = share(profile_of("grace"))
    second = member_of(alpha, "0788111112", name="Second Person")
    other = client.__class__()
    into_community(other, second, "second")
    other.post(
        reverse("community:m_post_like", args=[second.card_token, made.public_id]), {"on": "1"}
    )

    page = other.get(url("post", second, made.public_id))

    assert page.status_code == 200 and "<span>1</span>" in page.content.decode()


def test_only_a_coach_can_be_followed(alpha, add_staff, grace, client, sign_in):
    trainer = coach_of(add_staff, alpha, "0788333333")
    coach_client = sign_in(trainer)
    coach_client.get(reverse("community:s_home"))
    coach_client.post(reverse("community:s_welcome"), {"username": "coach_eric"})
    me, coach = profile_of("grace"), profile_of("coach_eric")

    posts.set_follow(me, coach, True)
    assert posts.is_following(me, coach)
    with pytest.raises(InvalidDetails):
        posts.set_follow(coach, me, True)  # a member cannot be followed
    with pytest.raises(InvalidDetails):
        posts.set_follow(coach, coach, True)  # nobody follows themselves


def test_saved_posts_are_listed_for_the_person_who_saved_them(grace, client):
    made = share(profile_of("grace"), text="Keep this one")
    client.post(
        reverse("community:m_post_save", args=[grace.card_token, made.public_id]), {"on": "1"}
    )

    page = client.get(url("saved", grace)).content.decode()

    assert "Keep this one" in page


# --- Deleting ---


def test_deleting_wipes_the_content_and_hides_the_post_everywhere(grace, client):
    me = profile_of("grace")
    made = share(me, text="Oops", link_url="https://youtu.be/dQw4w9WgXcQ", photo=jpeg())
    client.post(
        reverse("community:m_post_save", args=[grace.card_token, made.public_id]), {"on": "1"}
    )

    client.post(reverse("community:m_post_delete", args=[grace.card_token, made.public_id]))

    made.refresh_from_db()
    assert made.deleted_at is not None
    assert (made.text, made.link_url, made.photo) == ("", "", None)
    assert Post.objects.filter(pk=made.pk).exists()  # the row stays for reports
    for page in ("home", "saved", "me"):
        assert "Oops" not in client.get(url(page, grace)).content.decode()
    assert (
        client.get(reverse("community:m_post", args=[grace.card_token, made.public_id])).status_code
        == 404
    )


def test_only_the_author_can_delete(alpha, grace):
    made = share(profile_of("grace"))
    other = member_of(alpha, "0788111112", name="Second Person")
    from django.test import Client

    stranger = Client()
    into_community(stranger, other, "second")

    stranger.post(reverse("community:m_post_delete", args=[other.card_token, made.public_id]))

    made.refresh_from_db()
    assert made.deleted_at is None and made.text == "Squat deep"


def test_a_hidden_post_is_not_shown(grace, client):
    from django.utils import timezone

    made = share(profile_of("grace"), text="Under review")
    made.hidden_at, made.hidden_reason = timezone.now(), "reports"
    made.save()

    assert "Under review" not in client.get(url("home", grace)).content.decode()


# --- The feeds ---


def test_the_all_feed_shows_everybody_and_the_gym_feed_only_my_gyms_people(
    alpha, bravo, grace, client
):
    near = member_of(alpha, "0788111112", name="Near Person")
    far = member_of(bravo, "0788222222", name="Far Person")
    from django.test import Client

    for member, name in ((near, "near"), (far, "far")):
        into_community(Client(), member, name)
    share(profile_of("near"), text="From my gym")
    share(profile_of("far"), text="From another gym")

    everything = client.get(url("home", grace)).content.decode()
    mine = client.get(url("home", grace), {"feed": "gym"}).content.decode()

    assert "From my gym" in everything and "From another gym" in everything
    assert "From my gym" in mine and "From another gym" not in mine


def test_the_following_feed_shows_only_the_coaches_i_follow(
    alpha, add_staff, grace, client, sign_in
):
    trainer = coach_of(add_staff, alpha, "0788333333")
    other_trainer = coach_of(add_staff, alpha, "0788333334", "Coach Two")
    for staff, name in ((trainer, "coach_eric"), (other_trainer, "coach_two")):
        c = sign_in(staff)
        c.get(reverse("community:s_home"))
        c.post(reverse("community:s_welcome"), {"username": name})
    share(profile_of("coach_eric"), text="From the coach I follow")
    share(profile_of("coach_two"), text="From the other coach")
    posts.set_follow(profile_of("grace"), profile_of("coach_eric"), True)

    page = client.get(url("home", grace), {"feed": "following"}).content.decode()

    assert "From the coach I follow" in page and "From the other coach" not in page


def test_search_by_words_and_by_topic(grace, client):
    me = profile_of("grace")
    share(me, text="Deadlift form tips", topic="training")
    share(me, text="Protein at breakfast", topic="nutrition")

    by_words = client.get(url("home", grace), {"q": "deadlift"}).content.decode()
    by_topic = client.get(url("home", grace), {"topic": "nutrition"}).content.decode()

    assert "Deadlift form" in by_words and "Protein at" not in by_words
    assert "Protein at" in by_topic and "Deadlift form" not in by_topic


def test_a_page_holds_twenty_posts(grace):
    me = profile_of("grace")
    for n in range(23):
        share(me, text=f"Post number {n}")

    first = posts.feed(me, which="all", page=1)
    second = posts.feed(me, which="all", page=2)

    assert len(first.posts) == 20 and first.has_next and not first.has_previous
    assert len(second.posts) == 3 and not second.has_next and second.has_previous


def test_new_posts_since_the_last_visit_are_marked_new(alpha, grace, client):
    from django.test import Client

    other = member_of(alpha, "0788111112", name="Second Person")
    into_community(Client(), other, "second")
    client.get(url("home", grace))  # opening the feed remembers the time
    share(profile_of("second"), text="Fresh post")
    share(profile_of("grace"), text="My own post")

    page = client.get(url("home", grace)).content.decode()

    assert page.count('class="c-new"') == 1  # the other person's, not mine


# --- What each age may do ---


def test_a_teen_without_consent_cannot_post_but_can_like_follow_save_and_search(
    alpha, grace, client
):
    teen = member_of(alpha, "0788555555", name="Young One", born=TEEN, consent=False)
    from django.test import Client

    kid = Client()
    into_community(kid, teen, "young_one")
    made = share(profile_of("grace"), text="Something to like")

    with pytest.raises(PermissionDenied):
        share(profile_of("young_one"))
    assert kid.get(url("post_new", teen)).status_code in (200, 403)
    posts.set_like(profile_of("young_one"), made, True)
    posts.set_save(profile_of("young_one"), made, True)
    page = kid.get(url("home", teen), {"q": "like"}).content.decode()
    assert "Something to like" in page and "Share something" not in page


def test_a_teen_with_consent_can_post(alpha, client):
    teen = member_of(alpha, "0788555555", name="Young One", born=TEEN, consent=True)
    into_community(client, teen, "young_one")

    assert share(profile_of("young_one")).pk
    assert community.can_take_part(profile_of("young_one"))
