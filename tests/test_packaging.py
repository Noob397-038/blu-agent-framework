"""The room as systemd makes it: Blu's units keep it airtight."""

import configparser
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNITS = ROOT / "packaging" / "systemd"


def unit(name: str) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(strict=False, interpolation=None)
    parser.optionxform = str
    parser.read(UNITS / name)
    return parser


class RoomTests(unittest.TestCase):
    def test_every_blu_service_has_no_network_and_its_own_account(self):
        for name in ("blu-engine.service", "blu-gate.service", "blu-vault.service", "blu-mind.service"):
            service = unit(name)["Service"]
            self.assertEqual(service["PrivateNetwork"], "yes", name)
            self.assertEqual(service["NoNewPrivileges"], "yes", name)
            self.assertEqual(service["User"], name.removesuffix(".service"), name)

    def test_the_messenger_alone_has_the_internet_and_reaches_nothing_else_of_blus(self):
        reach = unit("blu-reach.service")["Service"]
        self.assertNotIn("PrivateNetwork", reach)                           # Gmail, Telegram, Discord
        self.assertEqual((reach["User"], reach["NoNewPrivileges"], reach["ProtectSystem"]), ("blu-reach", "yes", "strict"))
        for folder in ("/var/lib/blu/vault", "/var/lib/blu/room/memory", "/var/lib/blu/room/quarantine"):
            self.assertIn(folder, reach["InaccessiblePaths"])
        self.assertEqual(sorted(reach["ReadWritePaths"].split()), ["/run/blu", "/var/lib/blu/audit", "/var/lib/blu/reach",
                                                                  "/var/lib/blu/room/in/reach", "/var/lib/blu/room/out/reach"])

    def test_blu_can_never_reach_the_quarantine_or_the_vault(self):
        mind = unit("blu-mind.service")["Service"]
        self.assertIn("/var/lib/blu/room/quarantine", mind["InaccessiblePaths"])
        self.assertIn("/var/lib/blu/vault", mind["InaccessiblePaths"])
        self.assertIn("/var/lib/blu/room/in", mind["ReadOnlyPaths"])
        self.assertEqual(mind["ProtectHome"], "yes")

    def test_the_room_folders_exist_in_tmpfiles(self):
        text = (ROOT / "packaging" / "tmpfiles.conf").read_text()
        for folder in ("quarantine", "in", "out", "handoff", "rejected", "jobs", "memory"):
            self.assertIn(f"/var/lib/blu/room/{folder} ", text)

    def test_the_hook_runs_the_full_suite(self):
        hook = (ROOT / ".githooks" / "pre-commit").read_text()
        self.assertIn("unittest discover tests", hook)
        self.assertIn("exit 1", hook)



class ModelPackageTests(unittest.TestCase):
    def test_a_new_model_gets_its_package_and_notes_and_one_made_before_is_kept(self):
        import importlib.util
        import shutil
        import tempfile
        spec = importlib.util.spec_from_file_location("bundle", Path(__file__).resolve().parents[1] / "packaging/bundle.py")
        bundle = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(bundle)
        out = Path(tempfile.mkdtemp(prefix="blu-models-"))
        self.addCleanup(shutil.rmtree, out, True)
        model = next(iter(bundle.MODELS.values()))
        (out / "models" / model.folder).mkdir(parents=True)
        (out / "models" / model.folder / "weights.bin").write_bytes(b"w" * 10)
        manifest = {model.folder: {"model": model.id, "kind": model.kind, "licence": model.licence,
                                   "files": {"weights.bin": [10, bundle.sha256(out / "models" / model.folder / "weights.bin")]}}}
        [made] = bundle.model_packages(out, manifest, None, test=True)
        self.assertTrue(made.is_file())
        notes = (made.parent / "docs" / "CHANGES.md").read_text()
        self.assertIn(f"with Blu {bundle.VERSION}.", notes)
        self.assertIn("(its TEST key)", notes)
        self.assertEqual(bundle.model_packages(out, manifest, None), [made])          # made before: kept, not made again


if __name__ == "__main__":
    unittest.main()


class SystemdSaysSoTests(unittest.TestCase):
    """systemd's own tools read Blu's files without an error (the first image build stopped on one)."""

    def run_tool(self, *argv):
        import shutil
        import subprocess
        if shutil.which(argv[0]) is None:
            self.skipTest(f"no {argv[0]} here")
        return subprocess.run(argv, capture_output=True, text=True)

    def test_sysusers(self):
        done = self.run_tool("systemd-sysusers", "--dry-run", str(ROOT / "packaging/sysusers.conf"))
        self.assertNotIn("sysusers.conf:", done.stderr)            # every complaint names the file and line

    def test_tmpfiles(self):
        import tempfile
        with tempfile.TemporaryDirectory() as root:
            done = self.run_tool("systemd-tmpfiles", "--dry-run", f"--root={root}", "--create",
                                 str(ROOT / "packaging/tmpfiles.conf"))
        complaints = [line for line in done.stderr.splitlines()
                      if "tmpfiles.conf:" in line and "Failed to resolve" not in line]   # Blu's accounts exist on Blu AOS only
        self.assertEqual(complaints, [])

    def test_units(self):
        done = self.run_tool("systemd-analyze", "verify", "--man=no", *map(str, sorted(UNITS.glob("*.service"))))
        mine = [line for line in (done.stdout + done.stderr).splitlines() if "blu-" in line]
        self.assertEqual(mine, [])


class ReachableTests(unittest.TestCase):
    """Every folder a service must write is reachable by its account through every folder above it, by the modes and
    groups packaging/ sets (VM, 7 Nov: blu-reach could not pass room/in, so no mail result ever reached Blu)."""

    def accounts(self) -> dict:
        groups: dict[str, set] = {}
        for line in (ROOT / "packaging" / "sysusers.conf").read_text().splitlines():
            words = line.split()
            if len(words) >= 2 and words[0] == "u":
                groups.setdefault(words[1], set()).add(words[1])
            elif len(words) >= 3 and words[0] == "m":
                groups.setdefault(words[1], set()).add(words[2])
        return groups

    def folders(self) -> dict:
        found = {}
        for line in (ROOT / "packaging" / "tmpfiles.conf").read_text().splitlines():
            words = line.split()
            if len(words) >= 5 and words[0] == "d":
                found[words[1]] = (int(words[2], 8), words[3], words[4])
        return found

    def passes(self, account: str, mode: int, owner: str, group: str, groups: set, bits: int) -> bool:
        if account == owner:
            return bool(mode & (bits << 6))
        if group in groups:
            return bool(mode & (bits << 3))
        return bool(mode & bits)

    def test_each_service_reaches_what_it_writes(self):
        accounts, folders = self.accounts(), self.folders()
        for name in sorted(UNITS.glob("blu-*.service")):
            service = unit(name.name)["Service"]
            account = service["User"]
            groups = accounts.get(account, set()) | {service.get("Group", account)} \
                | set(service.get("SupplementaryGroups", "").split())
            for target in service.get("ReadWritePaths", "").split():
                if not target.startswith("/var/lib/blu"):
                    continue
                path = Path(target)
                for above in [p for p in reversed(path.parents) if str(p) in folders] + [path]:
                    if str(above) not in folders:
                        continue
                    mode, owner, group = folders[str(above)]
                    self.assertTrue(self.passes(account, mode, owner, group, groups, 1),
                                    f"{account} cannot pass {above} on the way to {target}")
                mode, owner, group = folders[target] if target in folders else (0o777, account, account)
                self.assertTrue(self.passes(account, mode, owner, group, groups, 2), f"{account} cannot write {target}")
