//! JSONL ingest + emit CLI atomic heartbeat.
use fleet_gif_core::ingest::parse_jsonl;
use fleet_gif_core::model::Status;
#[test]
fn ingest_latest_wins_and_counts_errors() {
    let f=parse_jsonl("{\"agent\":\"a\",\"lane\":\"l\",\"status\":\"working\",\"note\":\"x\",\"ts\":1}\nnot json\n{\"agent\":\"a\",\"lane\":\"l\",\"status\":\"done\",\"note\":\"y\",\"ts\":2}\n");
    assert_eq!(f.ingest_errors,1); assert_eq!(f.lanes.len(),1);
    assert_eq!(f.lanes[0].status,Status::Done);
}
#[test]
fn emit_appends_timestamped_heartbeat() {
    let dir=std::env::temp_dir().join(format!("fleet-emit-{}",std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let file=dir.join("fleet.jsonl");
    for (status,now) in [("working","1700000000"),("done","1700000060")] {
        let out=std::process::Command::new(env!("CARGO_BIN_EXE_fleet-gif"))
            .args(["emit","scout","build",status,"cargo test","--file",file.to_str().unwrap(),"--now",now])
            .output().unwrap();
        assert!(out.status.success(),"{}",String::from_utf8_lossy(&out.stderr));
    }
    let text=std::fs::read_to_string(&file).unwrap();
    assert_eq!(text.lines().count(),2);
    assert!(text.contains("\"ts\":1700000000"));
    let f=parse_jsonl(&text); assert_eq!(f.lanes[0].status,Status::Done);
    let _=std::fs::remove_dir_all(dir);
}
