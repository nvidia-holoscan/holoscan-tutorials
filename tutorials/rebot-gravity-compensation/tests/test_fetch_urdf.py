# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
# http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Check URDF integrity and XML handling without network or robot dependencies."""

import hashlib
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from defusedxml.common import EntitiesForbidden

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("fetch_urdf", ROOT / "scripts/fetch-urdf.py")
fetch_urdf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch_urdf)


class FetchUrdfTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.destination = Path(directory.name) / "model/robot.urdf"

    def fetched_source(self, source, *, verified=True):
        # Mock only Git/network access; exercise the real checksum, parser and writer.
        self.enterContext(patch.object(fetch_urdf.subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0),
            subprocess.CompletedProcess([], 0, stdout=source),
        ]))
        if verified:
            self.enterContext(patch.object(fetch_urdf, "SOURCE_SHA256",
                                           hashlib.sha256(source).hexdigest()))

    def test_preserves_dynamics_and_removes_rendering_geometry(self):
        source = b'''<robot name="arm &amp; gripper">
  <material name="paint"/>
  <link name="base"><inertial><mass value="2"/></inertial><visual/><collision/></link>
  <link name="arm"/>
  <joint name="hinge" type="revolute"><parent link="base"/><child link="arm"/>
    <origin xyz="0 0 1"/><axis xyz="0 1 0"/><limit lower="-1" upper="1" effort="2" velocity="3"/>
  </joint>
</robot>'''
        self.fetched_source(source)
        fetch_urdf.fetch_urdf(self.destination)
        model = ET.fromstring(self.destination.read_bytes())
        self.assertEqual(model.attrib, {"name": "arm & gripper"})
        self.assertEqual([child.tag for child in model], ["link", "link", "joint"])
        self.assertEqual(model.find("link/inertial/mass").attrib, {"value": "2"})
        self.assertFalse(any(node.tag in {"visual", "collision", "material"}
                             for node in model.iter()))
        self.assertEqual(ET.tostring(model.find("joint")),
                         ET.tostring(ET.fromstring(source).find("joint")))

    def test_rejects_nested_entities_even_with_matching_checksum(self):
        self.fetched_source(b'''<!DOCTYPE robot [
<!ENTITY mass "payload"><!ENTITY repeated "&mass;&mass;">]>
<robot name="&repeated;"/>''')
        with self.assertRaises(EntitiesForbidden):
            fetch_urdf.fetch_urdf(self.destination)
        self.assertFalse(self.destination.parent.exists())

    def test_rejects_external_entity_declarations(self):
        self.fetched_source(b'''<!DOCTYPE robot [
<!ENTITY external SYSTEM "file:///unused-urdf-entity">]><robot/>''')
        with self.assertRaises(EntitiesForbidden):
            fetch_urdf.fetch_urdf(self.destination)
        self.assertFalse(self.destination.parent.exists())

    def test_checksum_mismatch_fails_before_parsing_or_overwriting(self):
        self.fetched_source(b"not XML", verified=False)
        self.destination.parent.mkdir()
        self.destination.write_bytes(b"existing model")
        with self.assertRaisesRegex(RuntimeError, "URDF checksum mismatch"):
            fetch_urdf.fetch_urdf(self.destination)
        self.assertEqual(self.destination.read_bytes(), b"existing model")


if __name__ == "__main__":
    unittest.main()
