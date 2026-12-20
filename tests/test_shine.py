import json, os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__),".."))
import shine
NOW=1797800000
def fixture(d):
    shine.onboard(d,NOW); return f"{d}/decisions.jsonl",f"{d}/checkins.jsonl"
def test_all():
    with tempfile.TemporaryDirectory() as d:
        dec,chk=fixture(d); q=shine.items(dec,chk,NOW)
        assert q and q[0]["id"]=="demo-dec-1", q
        md=shine.cards_md(q,NOW); assert "Ship the demo fix" in md and "--expect-proposal-hash" in md
        h=shine.cards_html(q,NOW); assert "<script" not in h and "http" not in h.split("<code>")[0]
        v=shine.voice(q); assert v["words"]<=28 and v["source_ids"]
        assert shine.voice([])["script"].startswith("All clear")
        hh=shine.health(chk,NOW); assert hh["lanes"]==1 and "score" not in hh
        # escaping
        q[0]["question"]="<script>alert(1)</script>"
        assert "<script>alert" not in shine.cards_html(q,NOW)
        # unknown CoD never $0 theatre
        assert "unknown" in shine.cod({"cost_of_delay_source":"unknown x","cost_of_delay_reported_per_hour":None})
    print("test_shine PASS")
if __name__=="__main__": test_all()
