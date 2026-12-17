import json

from tools import telemetry_privacy_check as t


def test_OBS_privacy_check_clean_and_hit(tmp_path, capsys):
    clean = tmp_path / "clean.log"
    clean.write_text(json.dumps({"event": "appointment.booked", "patient_ref": "p_7f3a91c20b4e", "status": 201}) + "\n")
    assert t.main([str(tmp_path)]) == 0
    dirty = tmp_path / "sub" / "dirty.log"
    dirty.parent.mkdir()
    dirty.write_text('{"event":"x"}\nregistered Zorbin Quillfeather ok\ncall 9000070003 now\ncanary NOTE alpha 7731\n')
    assert t.main([str(tmp_path)]) == 1
    out = capsys.readouterr().out
    assert "dirty.log:2" in out and "dirty.log:3" in out and "dirty.log:4" in out
    assert "Quillfeather ok" not in out          # the log line itself is never echoed
