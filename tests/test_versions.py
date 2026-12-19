from io import BytesIO
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from scripts import versions as v


class Versions(unittest.TestCase):
    def setUp(self):
        self.old = {"OPENWRT_VERSION": "25.12.5", "IMAGEBUILDER_IMAGE": v.IMAGE + "a" * 64}
        self.releases = {"stable_version": "25.12.6"}
        self.tag = {"digest": "sha256:" + "c" * 64}
        self.old_tag = {"digest": "sha256:" + "a" * 64}

    def resolve(self, *responses):
        with patch.object(v, "api", side_effect=responses):
            return v.resolve(self.old)

    def test_patch_update(self):
        self.assertEqual(self.resolve(self.releases, self.tag), {
            "OPENWRT_VERSION": "25.12.6", "IMAGEBUILDER_IMAGE": v.IMAGE + "c" * 64})

    def test_cross_series_keeps_latest_stable_patch(self):
        self.releases.update(stable_version="26.1.0", versions_list=["25.12.6", "25.12.7-rc1"])
        result = self.resolve(self.releases, self.tag)
        self.assertEqual(result["OPENWRT_VERSION"], "25.12.6")

    def test_pending_image_rechecks_pinned_digest(self):
        self.assertEqual(self.resolve(self.releases, None, self.old_tag), self.old)
        with self.assertRaises(ValueError):
            self.resolve(self.releases, None, self.tag)

    def test_fail_closed(self):
        for responses in [
            (dict(stable_version="25.12.4"),),
            (dict(stable_version="25.12.5"), self.tag),
            (self.releases, {}),
            (self.releases, {"digest": "sha256:"}),
            (self.releases, RuntimeError("timeout")),
        ]:
            with self.subTest(responses=responses):
                with self.assertRaises((ValueError, KeyError, RuntimeError)):
                    self.resolve(*responses)

    def test_invalid_job_output(self):
        for changes in [dict(OPENWRT_VERSION="26.1.0"), dict(OPENWRT_VERSION="25.12.4"),
                        dict(IMAGEBUILDER_IMAGE="untrusted"), dict(EXTRA="X")]:
            with self.assertRaises(ValueError):
                v.validate({**self.old, **changes}, self.old)
        with self.assertRaises(ValueError):
            v.validate({"OPENWRT_VERSION": "25.12.6"}, self.old)

    def test_missing_release_is_distinct_from_request_failure(self):
        url = "https://example.org/tag"
        with patch.object(v, "build_opener") as opener, patch.object(v.time, "sleep"):
            request = opener.return_value.open
            request.side_effect = HTTPError(url, 404, "missing", {}, BytesIO())
            self.assertIsNone(v.api(url, optional=True))
            with self.assertRaises(ValueError):
                v.api(url)
            request.reset_mock()
            request.side_effect = TimeoutError("timeout")
            with self.assertRaises(TimeoutError):
                v.api(url, optional=True)
            self.assertEqual(request.call_count, 4)
