// fleet-gif: zero-dependency Rust. JSONL checkins -> animated GIF89a.
// Usage: fleet-gif [checkins.jsonl] [out.gif] [now_epoch]          (full render / compaction)
//        fleet-gif append [checkins.jsonl] [fleet.gif] <agent> <lane> [now_epoch]
// DEFAULT is human-first: ~400px wide, plain-word header ("6 NEED YOU" /
// "6 BLOCKED  4 WORKING" / "57 DONE  1 STALE  18:16Z"), one named row per
// exception/working/stale lane (status WORD + agent/lane, color+shape+word),
// done collapsed to one row, legend footer in-frame. FLEET_MICRO=1 selects
// the old micro grid exactly (coded header, cells, geometry/theme layout).
// Append micro-stacks ONLY when triage (counts + header color) AND layout
// identity are unchanged, so frame 0's triage stays current: append header +
// changed row/cell sub-rectangles (disposal=1) before the trailer. Any
// triage/order/geometry/mode change compacts (full render), so frame 0 is
// never stale triage. Human themes: palette + header show/hide apply; grid
// layout keys and status-initial glyph overrides are micro-mode only.
use std::collections::HashMap;
use std::fs;
use std::time::{SystemTime, UNIX_EPOCH};

#[derive(Clone)]
struct Checkin { agent:String, lane:String, status:String, note:String, ts:i64, seq:i64 }

fn field(line:&str, key:&str)->String{
    let pat=format!("\"{}\"",key);
    if let Some(i)=line.find(&pat){
        let rest=&line[i+pat.len()..];
        if let Some(c)=rest.find(':'){
            let v=rest[c+1..].trim_start();
            if v.starts_with('"'){
                let mut out=String::new(); let mut esc=false;
                let mut chars=v[1..].chars().peekable();
                while let Some(ch)=chars.next(){
                    if esc{match ch{'n'=>out.push('\n'),'t'=>out.push('\t'),'r'=>out.push('\r'),
                        'u'=>{let h:String=chars.by_ref().take(4).collect();
                            out.push(char::from_u32(u32::from_str_radix(&h,16).unwrap_or(0xfffd)).unwrap_or('\u{fffd}'));}
                        _=>out.push(ch)}esc=false;}
                    else if ch=='\\'{esc=true;}
                    else if ch=='"'{break;}
                    else{out.push(ch);}
                }
                return out;
            } else {
                let end=v.find(|ch:char| !(ch.is_ascii_digit()||ch=='-')).unwrap_or(v.len());
                return v[..end].to_string();
            }
        }
    }
    String::new()
}

// 3x5 glyphs for status initials + digits
fn glyph(c:char)->[u8;5]{
    match c{
        'W'=>[0b10001,0b10001,0b10101,0b10101,0b01010],
        'D'=>[0b11110,0b10001,0b10001,0b10001,0b11110],
        'B'=>[0b11110,0b10001,0b11110,0b10001,0b11110],
        'N'=>[0b10001,0b11001,0b10101,0b10011,0b10001],
        'F'=>[0b11111,0b10000,0b11110,0b10000,0b10000],
        'S'=>[0b01111,0b10000,0b01110,0b00001,0b11110],
        '0'=>[0b01110,0b10001,0b10011,0b10101,0b01110],
        '1'=>[0b00100,0b01100,0b00100,0b00100,0b01110],
        '2'=>[0b01110,0b10001,0b00010,0b00100,0b11111],
        '3'=>[0b11110,0b00001,0b01110,0b00001,0b11110],
        '4'=>[0b00010,0b00110,0b01010,0b11111,0b00010],
        '5'=>[0b11111,0b10000,0b11110,0b00001,0b11110],
        '6'=>[0b01110,0b10000,0b11110,0b10001,0b01110],
        '7'=>[0b11111,0b00001,0b00010,0b00100,0b00100],
        '8'=>[0b01110,0b10001,0b01110,0b10001,0b01110],
        '9'=>[0b01110,0b10001,0b01111,0b00001,0b01110],
        'A'=>[0b01110,0b10001,0b11111,0b10001,0b10001],
        'C'=>[0b01110,0b10001,0b10000,0b10001,0b01110],
        'E'=>[0b11111,0b10000,0b11110,0b10000,0b11111],
        'G'=>[0b01110,0b10001,0b10111,0b10001,0b01111],
        'H'=>[0b10001,0b10001,0b11111,0b10001,0b10001],
        'I'=>[0b01110,0b00100,0b00100,0b00100,0b01110],
        'J'=>[0b00111,0b00010,0b00010,0b10010,0b01100],
        'K'=>[0b10001,0b10010,0b11100,0b10010,0b10001],
        'L'=>[0b10000,0b10000,0b10000,0b10000,0b11111],
        'M'=>[0b10001,0b11011,0b10101,0b10001,0b10001],
        'O'=>[0b01110,0b10001,0b10001,0b10001,0b01110],
        'P'=>[0b11110,0b10001,0b11110,0b10000,0b10000],
        'Q'=>[0b01110,0b10001,0b10101,0b10010,0b01101],
        'R'=>[0b11110,0b10001,0b11110,0b10010,0b10001],
        'T'=>[0b11111,0b00100,0b00100,0b00100,0b00100],
        'U'=>[0b10001,0b10001,0b10001,0b10001,0b01110],
        'V'=>[0b10001,0b10001,0b10001,0b01010,0b00100],
        'X'=>[0b10001,0b01010,0b00100,0b01010,0b10001],
        'Y'=>[0b10001,0b01010,0b00100,0b00100,0b00100],
        'Z'=>[0b11111,0b00010,0b00100,0b01000,0b11111],
        '?'=>[0b01110,0b10001,0b00010,0b00100,0b00100],
        '!'=>[0b00100,0b00100,0b00100,0b00000,0b00100],
        '-'=>[0,0,0b01110,0,0],
        '.'=>[0,0,0,0b00110,0b00110],
        '/'=>[0b00001,0b00010,0b00100,0b01000,0b10000],
        ':'=>[0,0b00100,0,0b00100,0],
        '+'=>[0b00100,0b00100,0b01110,0b00100,0b00100],
        '_'=>[0,0,0,0,0b11111],
        '='=>[0,0b01110,0,0b01110,0],
        '('=>[0b00010,0b00100,0b00100,0b00100,0b00010],
        ')'=>[0b01000,0b00100,0b00100,0b00100,0b01000],
        _=>[0;5]
    }
}

struct BitWriter{bytes:Vec<u8>,acc:u32,nbits:u32}
impl BitWriter{
    fn new()->Self{BitWriter{bytes:Vec::new(),acc:0,nbits:0}}
    fn write(&mut self,code:u16,size:u32){
        self.acc|=(code as u32)<<self.nbits; self.nbits+=size;
        while self.nbits>=8{self.bytes.push((self.acc&0xff) as u8);self.acc>>=8;self.nbits-=8;}
    }
    fn finish(mut self)->Vec<u8>{ if self.nbits>0{self.bytes.push((self.acc&0xff) as u8);} self.bytes }
}

// Proper GIF LZW, min code size 4 (16-color palette).
fn lzw(pixels:&[u8])->Vec<u8>{
    const MIN:u32=4; const CLEAR:u16=16; const EOI:u16=17;
    let mut w=BitWriter::new();
    let mut dict:HashMap<(u16,u8),u16>=HashMap::new();
    let mut next:u16=18; let mut size:u32=MIN+1;
    w.write(CLEAR,size);
    if pixels.is_empty(){w.write(EOI,size);return w.finish();}
    let mut prefix:u16=pixels[0] as u16;
    for &k in &pixels[1..]{
        if let Some(&code)=dict.get(&(prefix,k)){ prefix=code; }
        else{
            w.write(prefix,size);
            if next<4096{
                dict.insert((prefix,k),next); next+=1;
                // decoder lags encoder by one entry
                if next-1==(1u16<<size) && size<12 { size+=1; }
            } else {
                w.write(CLEAR,size); dict.clear(); next=18; size=MIN+1;
            }
            prefix=k as u16;
        }
    }
    w.write(prefix,size);
    w.write(EOI,size);
    w.finish()
}

fn sub_blocks(out:&mut Vec<u8>, data:&[u8]){
    for chunk in data.chunks(255){ out.push(chunk.len() as u8); out.extend_from_slice(chunk); }
    out.push(0);
}

// Theme: --theme <preset|file> > $FLEET_THEME > ./theme.json > dark.
// Presets mirror theme.py (parity tested). Layout grid_* keys override grid
// geometry; cell_w/cell_h/gap/header_h/label_w are flowchart geometry.
#[derive(Clone)]
struct Theme{palette:[[u8;3];16],cols:usize,cw:usize,ch:usize,gap:usize,header:usize,
    glyphs:[char;6],header_show:bool,name:String}
fn hex(h:&str)->[u8;3]{let h=h.trim_start_matches('#');
    let h=if h.len()==3{h.chars().flat_map(|c|[c,c]).collect::<String>()}else{h.to_string()};
    if h.len()!=6||!h.chars().all(|c|c.is_ascii_hexdigit()){
        eprintln!("theme: bad color {:?}: #rgb or #rrggbb",h);std::process::exit(2);}
    [u8::from_str_radix(&h[0..2],16).unwrap(),u8::from_str_radix(&h[2..4],16).unwrap(),
     u8::from_str_radix(&h[4..6],16).unwrap()]}
fn preset_colors(name:&str)->[(&'static str,&'static str);15]{
  // bg ink working done blocked needs failed stalled pulse muted border cyan header_alert header_warn header_ok
  match name{
   "light"=>[("bg","#f5f6f8"),("ink","#14181f"),("working","#1d8a3e"),("done","#2456a6"),("blocked","#c46a0a"),("needs_human","#c41e1e"),("failed","#a31e7d"),("stalled","#b8860b"),("pulse","#57c878"),("muted","#5a6472"),("border","#c9ced8"),("arrow","#8a94a3"),("header_alert","#c41e1e"),("header_warn","#d9a400"),("header_ok","#1d8a3e")],
   "colorblind"=>[("bg","#101418"),("ink","#f0f0f0"),("working","#009e73"),("done","#0072b2"),("blocked","#e69f00"),("needs_human","#d55e00"),("failed","#cc79a7"),("stalled","#f0e442"),("pulse","#56b4e9"),("muted","#bdbdbd"),("border","#333a42"),("arrow","#999999"),("header_alert","#d55e00"),("header_warn","#f0e442"),("header_ok","#009e73")],
   "high-contrast"=>[("bg","#000000"),("ink","#ffffff"),("working","#00ff66"),("done","#3399ff"),("blocked","#ffaa00"),("needs_human","#ff2222"),("failed","#ff00cc"),("stalled","#ffff00"),("pulse","#aaffcc"),("muted","#ffffff"),("border","#ffffff"),("arrow","#ffffff"),("header_alert","#ff2222"),("header_warn","#ffff00"),("header_ok","#00ff66")],
   _=>[("bg","#12141a"),("ink","#f0f2f5"),("working","#22a046"),("done","#2d5fb4"),("blocked","#d77d19"),("needs_human","#d22323"),("failed","#b9288c"),("stalled","#f0d228"),("pulse","#78f096"),("muted","#a5acb9"),("border","#282c36"),("arrow","#78828f"),("header_alert","#d22323"),("header_warn","#f0d228"),("header_ok","#22a046")]}}
fn section<'a>(text:&'a str,key:&str)->&'a str{
    // bounded to the section object: later keys must not leak in
    match text.find(&format!("\"{}\"",key)){
        Some(i)=>{let rest=&text[i..];
            let end=rest.find('}').map(|j|j+1).unwrap_or(rest.len());
            &rest[..end]}
        None=>""}}
fn load_theme(spec:Option<String>)->Theme{
    let spec=spec.or_else(||std::env::var("FLEET_THEME").ok())
        .or_else(||if std::path::Path::new("theme.json").exists(){Some("theme.json".into())}else{None})
        .unwrap_or_else(||"dark".into());
    let (name,text)=if ["dark","light","colorblind","high-contrast"].contains(&spec.as_str()){
        (spec.clone(),String::new())}
      else{let t=fs::read_to_string(&spec).unwrap_or_else(|_|{eprintln!("theme: cannot read {}",spec);std::process::exit(2)});
        let n=field(&t,"preset");(if n.is_empty(){"dark".into()}else{n},t)};
    if !["dark","light","colorblind","high-contrast"].contains(&name.as_str()){
        eprintln!("unknown theme preset {}: dark|light|colorblind|high-contrast",name);std::process::exit(2);}
    let mut palette=[[0u8;3];16];
    for (i,(k,v)) in preset_colors(&name).iter().enumerate(){
        let over=field(section(&text,"colors"),k);
        palette[i]=hex(if over.is_empty(){v}else{&over});}
    let lay=section(&text,"layout");
    let num=|k:&str,d:usize|field(lay,k).parse().unwrap_or(d);
    let gly=section(&text,"glyphs");
    let g=|k:&str,d:char|field(gly,k).chars().next().unwrap_or(d).to_ascii_uppercase();
    let header_show=!section(&text,"header").contains("\"show\":false")
        &&!section(&text,"header").contains("\"show\": false");
    Theme{palette,cols:num("grid_cols",4).clamp(1,64),cw:num("grid_cell_w",40).clamp(24,512),
      ch:num("grid_cell_h",24).clamp(18,512),gap:num("grid_gap",2).min(64),
      header:if header_show{num("grid_header_h",14).clamp(8,128)}else{0},
      glyphs:[g("working",'W'),g("done",'D'),g("blocked",'B'),g("needs_human",'N'),g("failed",'F'),g("stalled",'S')],
      header_show,name}}
fn print_theme(t:&Theme){
    let keys=["bg","ink","working","done","blocked","needs_human","failed","stalled","pulse","muted","border","arrow","header_alert","header_warn","header_ok"];
    println!("name={} cols={} cw={} ch={} gap={} header={}",t.name,t.cols,t.cw,t.ch,t.gap,t.header);
    for (i,k) in keys.iter().enumerate(){let p=t.palette[i];
        println!("{}=#{:02x}{:02x}{:02x}",k,p[0],p[1],p[2]);}}


// Triage-first ordering: who needs the human, then failures, then blocked
// (waiting on another agent/system), then stale working, fresh working,
// done last. Completions never bury exceptions.
fn rank(c:&Checkin,now:i64)->u8{
    match c.status.as_str(){
        "needs_human"=>0, "failed"=>1, "blocked"=>2,
        "working" if now-c.ts>900=>3, "expired"=>4, "working"=>5, "done"=>6, _=>1}}
fn sorted_cells(cells:&[Checkin],now:i64)->Vec<Checkin>{
    let mut v=cells.to_vec();
    // identity order inside a band: a check-in must not move its own cell
    // (append stays micro); age is shown by stale band + ticks, not position.
    v.sort_by(|a,b|rank(a,now).cmp(&rank(b,now))
        .then(a.agent.cmp(&b.agent)).then(a.lane.cmp(&b.lane)));
    v}
#[derive(Clone)]
struct Disp{c:Checkin,count:usize,members:Vec<(String,String)>,summary:bool}
// count==members.len(); a summary cell (fleet/*-more, fleet/done) folds
// count lanes of ONE band. Members let append repaint the summary cell a
// folded lane belongs to instead of forcing a full render.
fn indiv(c:Checkin)->Disp{let m=vec![(c.agent.clone(),c.lane.clone())];
    Disp{c,count:1,members:m,summary:false}}
fn summary(band:&[Checkin],lane:&str,label:&str,ts:i64)->Disp{
    // Group evidence in the legend note: which agents the folded lanes
    // belong to (top 4 by count, then "+k agents"). JSONL stays truth.
    let mut per:Vec<(String,usize)>=Vec::new();
    for c in band{match per.iter_mut().find(|(a,_)|*a==c.agent){
        Some(e)=>e.1+=1,None=>per.push((c.agent.clone(),1))}}
    per.sort_by(|a,b|b.1.cmp(&a.1).then(a.0.cmp(&b.0)));
    let groups:Vec<String>=per.iter().take(4).map(|(a,n)|format!("{}:{}",a,n)).collect();
    let more=if per.len()>4{format!(" +{} agents",per.len()-4)}else{String::new()};
    let mut c=band[0].clone();
    c.agent="fleet".into();c.lane=lane.into();c.ts=ts;
    c.note=format!("{} {} collapsed [{}]{}",band.len(),label,groups.join(","),more);
    Disp{members:band.iter().map(|c|(c.agent.clone(),c.lane.clone())).collect(),
        count:band.len(),c,summary:true}}
// Scale (v0.2): display is hard-capped at DISPLAY_CAP cells however many
// lanes exist, so canvas height and append bytes are bounded by the cap,
// not by fleet size. Past 24 lanes done collapses to one summary. Past
// the cap, quota is exception-first: needs/failed/blocked get individual
// cells (weighted among themselves) before ANY stale/fresh working lane
// gets one; working bands keep a reserved summary meanwhile. Every band
// keeps ONE summary cell for its remainder, in that band's own shape/color
// with its exact count. Exceptions are grouped, never dropped and never
// merged into a generic bucket; header counts stay exact at any scale.
const DISPLAY_CAP:usize=60;
fn display_cells(cells:&[Checkin],now:i64)->Vec<Disp>{
    let sorted=sorted_cells(cells,now);
    if sorted.len()<=24{return sorted.into_iter().map(indiv).collect();}
    // bands by rank: 0 needs, 1 failed, 2 blocked, 3 stale, 4 fresh, 5 done
    let mut bands:[Vec<Checkin>;7]=Default::default();
    for c in sorted{bands[rank(&c,now) as usize].push(c);}
    let done_sum=if bands[6].is_empty(){None}else{
        let newest=bands[6].iter().map(|c|c.ts).max().unwrap();
        Some(summary(&bands[6],"done","done",newest))};
    let indiv_n:usize=bands[..6].iter().map(|b|b.len()).sum();
    if indiv_n+done_sum.is_some() as usize<=DISPLAY_CAP{
        let mut out:Vec<Disp>=bands[..6].iter().flatten().cloned().map(indiv).collect();
        if let Some(d)=done_sum{out.push(d);}
        return out;}
    // Over cap: reserve one summary slot per non-empty band (+done), spend
    // the rest exception-first: weighted round-robin inside
    // needs/failed/blocked (x3/x2/x2) until they are all individual or the
    // budget is gone, only then stale, only then fresh working. A working
    // individual cell never displaces a folded exception.
    let reserve=bands[..6].iter().filter(|b|!b.is_empty()).count()
        +done_sum.is_some() as usize;
    let mut budget=DISPLAY_CAP.saturating_sub(reserve);
    let mut quota=[0usize;6];
    for cycle in [&[0usize,0,0,1,1,2,2][..],&[3,4][..],&[5][..]]{
        while budget>0{
            let mut progressed=false;
            for &b in cycle{
                if budget==0{break;}
                if quota[b]<bands[b].len(){quota[b]+=1;budget-=1;progressed=true;}}
            if !progressed{break;}}}
    // Backfill: a band shown in full frees its reserved summary slot.
    loop{
        let used:usize=quota.iter().sum::<usize>()
            +bands[..6].iter().zip(&quota).filter(|(b,q)|b.len()>**q).count()
            +done_sum.is_some() as usize;
        if used>=DISPLAY_CAP{break;}
        match (0..6).find(|&b|quota[b]<bands[b].len()){
            Some(b)=>quota[b]+=1,None=>break}}
    let names=[("needs-more","needs_human"),("failed-more","failed"),
        ("blocked-more","blocked"),("stale-more","stale working"),
        ("expired-more","expired"),("working-more","working")];
    let mut out:Vec<Disp>=Vec::new();
    for b in 0..6{
        if bands[b].is_empty(){continue;}
        // Exception bands: newest exception is ALWAYS individual (a fresh
        // escalation must not fold into the summary), then oldest waiting.
        // Other bands: oldest first. Display order inside band = identity.
        let mut by_age=bands[b].clone();
        by_age.sort_by(|x,y|x.ts.cmp(&y.ts).then(x.agent.cmp(&y.agent)).then(x.lane.cmp(&y.lane)));
        let q=quota[b].min(by_age.len());
        let (mut vis,fold)=if b<=2&&q>0&&q<by_age.len(){
            let mut idx:Vec<usize>=vec![by_age.len()-1];
            let mut i=0usize;
            while idx.len()<q{idx.push(i);i+=1;}
            idx.sort_unstable();
            (idx.iter().map(|&i|by_age[i].clone()).collect::<Vec<_>>(),
             (0..by_age.len()).filter(|i|!idx.contains(i))
                .map(|i|by_age[i].clone()).collect::<Vec<_>>())
        }else{
            let (v,f)=by_age.split_at(q);
            (v.to_vec(),f.to_vec())};
        vis.sort_by(|x,y|x.agent.cmp(&y.agent).then(x.lane.cmp(&y.lane)));
        out.extend(vis.into_iter().map(indiv));
        if fold.len()==1{out.push(indiv(fold[0].clone()));} // summary x1 = just show it
        else if !fold.is_empty(){
            // summary ts = oldest folded: stale/tick age is never hidden
            let oldest=fold.iter().map(|c|c.ts).min().unwrap();
            out.push(summary(&fold,names[b].0,names[b].1,oldest));}}
    if let Some(d)=done_sum{out.push(d);}
    debug_assert!(out.len()<=DISPLAY_CAP);
    out}
// Canvas geometry: bounded however large the fleet or theme. Past 24
// display cells columns widen (target <=8 rows) instead of growing a
// tall narrow strip nobody can scan. Width/height are capped at
// MAX_DIM by shrinking columns/cells, so the u16 GIF fields can never
// wrap and frame allocation stays bounded.
const MAX_DIM:usize=8192;
#[derive(Clone,Copy)]
struct Geom{cols:usize,cw:usize,ch:usize,gap:usize,header:usize,
    width:usize,height:usize}
// Exact counts are never abbreviated or clipped: geometry widens cells /
// canvas to fit them. min_cw fits the widest summary count (small digits
// at x=12, advance 5, plus freshness-tick clearance) and the 2-digit cell
// index; min_w fits the whole header label at scale 1 plus the HHMMZ
// stamp. A narrow theme therefore renders wider, never truncated.
fn header_label(cells:&[Checkin],now:i64,errors:usize)->String{
    // Actionable counts first, triage order: !needs Ffailed Bblocked
    // Wworking Ddone (main four always, incl. zeros; F/S/E when present).
    let k=counts(cells,now);
    let mut label=format!("!{}",fmt_count(k.needs));
    if k.failed>0{label+=&format!("F{}",fmt_count(k.failed));}
    label+=&format!("B{}W{}D{}",fmt_count(k.blocked),fmt_count(k.working),fmt_count(k.done));
    if k.stale>0{label+=&format!("S{}",fmt_count(k.stale));}
    if k.expired>0{label+=&format!("X{}",fmt_count(k.expired));}
    if errors>0{label+=&format!("E{}",fmt_count(errors));}
    label}
fn min_geometry(disp:&[Disp],cells:&[Checkin],now:i64,errors:usize,t:&Theme)
    ->(usize,usize){
    let mut cw=32usize.max(22+5*format!("{}",disp.len()).len());
    for d in disp{if d.summary{
        cw=cw.max(18+5*format!("{}",d.count).len());}}
    let min_w=if t.header>0{6*header_label(cells,now,errors).len()+36}else{0};
    (cw,min_w)}
fn geometry(n:usize,t:&Theme,min_cw:usize,min_w:usize)->Geom{
    let n=n.max(1);
    let mut cols=t.cols;
    if n>24{cols=cols.max((n+7)/8);}
    // ch>=21: count/index digit row (y14..19) plus border never clips
    let (mut cw,mut ch,gap,header)=(t.cw.max(min_cw),t.ch.max(21),t.gap,t.header);
    let width=|cols:usize,cw:usize|cols*cw+(cols+1)*gap;
    if width(cols,cw)<min_w{ // widen cells, keep the theme's column count
        cw=((min_w-(cols+1)*gap)+cols-1)/cols;
        cw=cw.max(min_cw);}
    while width(cols,cw)>MAX_DIM&&cols>1&&width(cols-1,cw)>=min_w{cols-=1;}
    if width(cols,cw)>MAX_DIM{
        let fit=(MAX_DIM-(cols+1)*gap)/cols;
        let exact=(min_w.saturating_sub((cols+1)*gap)+cols-1)/cols;
        cw=fit.max(min_cw).max(exact);}
    let rows=|cols:usize|(n+cols-1)/cols;
    let height=|cols:usize,ch:usize|header+rows(cols)*ch+(rows(cols)+1)*gap;
    while height(cols,ch)>MAX_DIM&&cols<64&&width(cols+1,cw)<=MAX_DIM{cols+=1;}
    if height(cols,ch)>MAX_DIM{
        ch=((MAX_DIM-header-(rows(cols)+1)*gap)/rows(cols)).max(21);}
    Geom{cols,cw,ch,gap,header,width:width(cols,cw),
        height:height(cols,ch)}}
fn themed(t:&Theme,g:&Geom)->Theme{let mut t=t.clone();
    t.cols=g.cols;t.cw=g.cw;t.ch=g.ch;t}
fn order_sig(disp:&[Disp])->String{ // FNV-1a over display identity+count
    let mut h:u64=0xcbf29ce484222325;
    for d in disp{for b in format!("{}/{}:{};",d.c.agent,d.c.lane,d.count).bytes(){
        h^=b as u64;h=h.wrapping_mul(0x100000001b3);}}
    format!("fleet-order:{:016x}",h)}
// Identity signature: geometry + cell identities, WITHOUT summary counts.
// A different identity sequence means positions moved = compact. (Count
// moves are caught separately by the triage signature: they compact too,
// so frame 0 counts stay current.)
fn cells_sig(disp:&[Disp],g:&Geom)->String{
    let mut h:u64=0xcbf29ce484222325;
    for b in format!("{}x{}x{}x{}x{};",g.cols,g.cw,g.ch,g.gap,g.header).bytes(){
        h^=b as u64;h=h.wrapping_mul(0x100000001b3);}
    for d in disp{for b in format!("{}/{};",d.c.agent,d.c.lane).bytes(){
        h^=b as u64;h=h.wrapping_mul(0x100000001b3);}}
    format!("fleet-cells:{:016x}",h)}
#[derive(Default,Clone,Copy)]
struct Counts{needs:usize,failed:usize,blocked:usize,working:usize,done:usize,stale:usize,expired:usize}
fn counts(cells:&[Checkin],now:i64)->Counts{let mut k=Counts::default();
    for c in cells{match c.status.as_str(){
        "needs_human"=>k.needs+=1,"failed"=>k.failed+=1,"blocked"=>k.blocked+=1,
        "working"=>{k.working+=1;if now-c.ts>900{k.stale+=1;}}
        "done"=>k.done+=1,"expired"=>k.expired+=1,_=>k.failed+=1}}k}
fn lum(p:[u8;3])->f64{let f=|v:u8|{let v=v as f64/255.0;
    if v<=0.03928{v/12.92}else{((v+0.055)/1.055).powf(2.4)}};
    0.2126*f(p[0])+0.7152*f(p[1])+0.0722*f(p[2])}
// Text on a status fill: whichever of bg/ink contrasts more (never color-alone,
// never white-on-yellow). Returns palette index 0 or 1.
fn text_on(fill:u8,t:&Theme)->u8{
    let l=lum(t.palette[fill as usize]);
    let ratio=|i:usize|{let x=lum(t.palette[i]);
        (l.max(x)+0.05)/(l.min(x)+0.05)};
    if ratio(0)>=ratio(1){0}else{1}}

fn status_of(c:&Checkin,now:i64,t:&Theme)->(u8,char){
    let age=now-c.ts; let g=t.glyphs;
    match c.status.as_str(){
        "working" if age>3600=>(6,g[5]),
        "working" if age>900=>(7,g[5]),
        "working"=>(2,g[0]), "done"=>(3,g[1]), "blocked"=>(4,g[2]),
        "needs_human"=>(5,g[3]), "failed"=>(6,g[4]), "expired"=>(7,'X'),
        _=>(6,'?'), // unknown: fail-visible
    }
}

fn draw_glyph(px:&mut [u8],w:usize,ch2:char,ox:usize,oy:usize,scale:usize,color:u8){
    let g=glyph(ch2); let h=if w>0{px.len()/w}else{0};
    for (ry,row) in g.iter().enumerate(){for rx in 0..5{
        if row>>(4-rx)&1==1{
            for dy in 0..scale{for dx in 0..scale{
                let (x,y)=(ox+rx*scale+dx,oy+ry*scale+dy);
                if x<w&&y<h{px[y*w+x]=color;}
            }}
        }
    }}
}
// Exact count at any scale, in the image itself: no K abbreviation
// (1000 and 1999 must not both read "1K"), no clipped digit (D1000 must
// not read D100). Geometry widens to fit; see min_geometry.
fn fmt_count(n:usize)->String{format!("{}",n)}

// One cell as CW x CH palette pixels. frame parity drives pulse/flash in full
// render; append mode passes frame=0 (steady state, cleanup re-animates).
fn cell_pixels(c:&Checkin,i:usize,now:i64,frame:usize,t:&Theme)->Vec<u8>{
    cell_pixels_n(c,i,now,frame,t,1,false)}
fn cell_pixels_n(c:&Checkin,i:usize,now:i64,frame:usize,t:&Theme,count:usize,summary:bool)->Vec<u8>{let (CW,CH)=(t.cw,t.ch);
    let (mut color,letter)=status_of(c,now,t);
    if c.status=="working"&&color==2&&frame%2==1{color=8;}
    let flash=(c.status=="needs_human")&&frame%2==1;
    let fill=if flash{1}else{color};
    let ink=text_on(fill,t);
    let mut px=vec![fill;CW*CH];
    // Shape language (color is never the only signal):
    // needs_human = double frame + '!' (waiting on YOU)
    // blocked     = pause bars + diagonal hatch (waiting on someone else)
    // failed      = X corners; stale working = dotted frame + S
    for y in 0..CH{for x in 0..CW{
        let edge=x==0||y==0||x==CW-1||y==CH-1;
        let inset=x==2||y==2||x==CW-3||y==CH-3;
        px[y*CW+x]=match c.status.as_str(){
            "needs_human" if edge||inset=>ink,
            "blocked" if edge=>10,
            "blocked" if (x+y)%6==0&&y>=CH-7=>ink, // hatch bottom strip
            "failed" if edge=>ink,
            "working" if now-c.ts>900&&edge&&(x+y)%2==0=>ink, // dotted stale frame
            _ if edge=>10,
            _=>fill};
    }}
    if c.status=="blocked"{ // pause bars, top-right
        for y in 3..11.min(CH-2){for x in [CW-9,CW-6]{if x<CW-2{px[y*CW+x]=ink;px[y*CW+x+1]=ink;}}}}
    if c.status=="needs_human"{draw_glyph(&mut px,CW,'!',CW-8,3,1,ink);}
    if c.status=="failed"{for k in 0..5{ // X corners
        px[(3+k)*CW+CW-8+k]=ink;px[(3+k)*CW+CW-4-k]=ink;}}
    draw_glyph(&mut px,CW,letter,4,4,2,ink);
    if summary{ // collapsed summary: letter + exact count, e.g. D42 / D1234
        let s=fmt_count(count);
        // big digits only when they fit whole; else small digits on the
        // index row (geometry guarantees the small form fits: min_cw)
        if count<100&&15+(s.len()-1)*11+10<=CW{
            for (j,d) in s.chars().enumerate(){
                draw_glyph(&mut px,CW,d,15+j*11,4,2,ink);}
        } else {
            for (j,d) in s.chars().enumerate(){
                draw_glyph(&mut px,CW,d,12+j*5,14,1,ink);}
        }
    } else {
        for (j,d) in format!("{}",i+1).chars().enumerate(){
            if 16+j*5+5<=CW{draw_glyph(&mut px,CW,d,16+j*5,14,1,ink);}}
    }
    // freshness ticks top-right under shape mark: 1 = >15m, 2 = >60m silent
    let ticks=if now-c.ts>3600{2}else if now-c.ts>900{1}else{0};
    for k in 0..ticks{for y in 12..15.min(CH-2){px[y*CW+CW-6-k*4]=ink;px[y*CW+CW-5-k*4]=ink;}}
    if !summary&&CH>=22{ // note bar only where it cannot merge digit row
        let bar=(c.note.len()/4).min(CW-6);
        for x in 0..bar{px[(CH-3)*CW+3+x]=ink;}}
    px
}

fn header_state(cells:&[Checkin],now:i64,errors:usize)->(bool,bool){
    let newest=cells.iter().map(|c|c.ts).max().unwrap_or(0);
    let unknown=cells.iter().any(|c|!matches!(c.status.as_str(),
        "working"|"done"|"blocked"|"needs_human"|"failed"|"expired"));
    let red=errors>0||cells.is_empty()||unknown||newest>now+300
        ||cells.iter().any(|c|matches!(c.status.as_str(),"needs_human"|"failed"))
        ||(newest>0&&now-newest>3600);
    let amber=cells.iter().any(|c|c.status=="blocked"||c.status=="expired"||(c.status=="working"&&now-c.ts>900))
        ||(newest>0&&now-newest>900);
    (red,amber)}
// Triage signature baked into the GIF comments at full render. Append
// micro-stacks only when the current signature matches frame 0's, so
// frame 0 header counts + color are always current triage; any change
// (green->amber, green->red, count move, stale crossing) compacts.
fn triage_sig(cells:&[Checkin],now:i64,errors:usize)->String{
    let k=counts(cells,now);
    let (red,amber)=header_state(cells,now,errors);
    format!("fleet-triage:!{}F{}B{}W{}D{}S{}X{}E{}R{}A{}",
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale,k.expired,errors,
        red as u8,amber as u8)}
fn header_pixels(cells:&[Checkin],width:usize,now:i64,t:&Theme)->Vec<u8>{
    header_pixels_err(cells,width,now,t,0)}
fn header_pixels_err(cells:&[Checkin],width:usize,now:i64,t:&Theme,errors:usize)->Vec<u8>{let HEADER=t.header;
    let (any_red,any_amber)=header_state(cells,now,errors);
    let head=if any_red{12}else if any_amber{13}else{14};
    let ink=text_on(head,t);
    let mut px=vec![head;width*HEADER];
    if HEADER>=8{
      let label=header_label(cells,now,errors);
      // freshness stamp HHMMZ (UTC, labelled Z) owns the right edge:
      // counts shrink to scale 1 and stop before it, never overpaint it.
      let stamp=format!("{:02}{:02}Z",(now.div_euclid(3600)).rem_euclid(24),(now.div_euclid(60)).rem_euclid(60));
      let stamp_x=width.saturating_sub(stamp.len()*6+2);
      let scale=if HEADER>=12&&label.len()*12+38<=width{2}else{1};
      let adv=if scale==2{12}else{6};
      let mut x=3usize;
      for ch in label.chars(){
        if x+5*scale<=stamp_x.saturating_sub(2){draw_glyph(&mut px,width,ch,x,2,scale,ink);}
        x+=adv;}
      let sy=if HEADER>=12{4}else{2};
      let mut x=stamp_x;
      for d in stamp.chars(){if x+5<width&&sy+5<=HEADER{draw_glyph(&mut px,width,d,x,sy,1,ink);}x+=6;}
    }
    px
}

// One GIF frame: graphic control (disposal, delay cs) + image descriptor
// sub-rectangle at (x,y) + LZW data. disposal=1 keeps previous canvas.
fn write_frame(gif:&mut Vec<u8>,x:usize,y:usize,w:usize,h:usize,px:&[u8],disposal:u8,delay_cs:u16){
    gif.extend_from_slice(&[0x21,0xF9,4,(disposal&7)<<2]);
    gif.extend_from_slice(&delay_cs.to_le_bytes());
    gif.extend_from_slice(&[0,0]);
    gif.push(0x2C);
    gif.extend_from_slice(&(x as u16).to_le_bytes());
    gif.extend_from_slice(&(y as u16).to_le_bytes());
    gif.extend_from_slice(&(w as u16).to_le_bytes());
    gif.extend_from_slice(&(h as u16).to_le_bytes());
    gif.push(0);
    gif.push(4); // LZW min code size
    sub_blocks(gif,&lzw(px));
}

// Duplicate JSON keys anywhere in the row (incl. \u-escaped spellings and
// nested objects shadowing a top-level field) make field extraction
// ambiguous -- first-wins could render green over a second "needs_human".
// Such rows are error rows (red), never silently first-wins. Escaped
// quotes inside string values are respected, so a note quoting JSON is fine.
fn has_dup_keys(line:&str)->bool{
    let mut keys:Vec<String>=Vec::new();
    let mut chars=line.chars().peekable();
    while let Some(ch)=chars.next(){
        if ch!='"'{continue;}
        let mut tok=String::new();
        while let Some(c)=chars.next(){
            match c{
                '"'=>break,
                '\\'=>match chars.next(){
                    Some('u')=>{let h:String=chars.by_ref().take(4).collect();
                        tok.push(char::from_u32(
                            u32::from_str_radix(&h,16).unwrap_or(0xfffd))
                            .unwrap_or('\u{fffd}'));}
                    Some('n')=>tok.push('\n'),Some('t')=>tok.push('\t'),
                    Some('r')=>tok.push('\r'),
                    Some(o)=>tok.push(o),None=>{}},
                c=>tok.push(c)}}
        let mut peek=chars.clone();
        while matches!(peek.peek(),Some(c) if c.is_whitespace()){peek.next();}
        if peek.peek()==Some(&':'){
            if keys.contains(&tok){return true;}
            keys.push(tok);}}
    false}
fn load_cells(in_path:&str)->Vec<Checkin>{load_cells_err(in_path).0}
fn load_cells_err(in_path:&str)->(Vec<Checkin>,usize){
    let (text,mut errors)=match fs::read_to_string(in_path){
        Ok(t)=>(t,0),Err(e)=>{eprintln!("error: cannot read {}: {}",in_path,e);(String::new(),1)}};
    let mut order:Vec<String>=Vec::new();
    let mut latest:HashMap<String,Checkin>=HashMap::new();
    for line in text.lines(){
        if line.trim().is_empty(){continue;}
        if line.len()>8192||!line.trim_end().ends_with('}'){errors+=1;continue;} // torn append quarantined as error row
        let c=Checkin{agent:field(line,"agent"),lane:field(line,"lane"),
            status:{let s=field(line,"status");if s=="needs-human"{"needs_human".into()}else{s}},note:field(line,"note"),
            ts:field(line,"ts").parse().unwrap_or(0),
            seq:field(line,"seq").parse().unwrap_or(0)};
        let valid_id=|v:&str|!v.is_empty()&&v.len()<=128
            &&v.chars().all(|ch|ch.is_ascii_alphanumeric()||"._/-".contains(ch));
        if has_dup_keys(line)||!valid_id(&c.agent)||!valid_id(&c.lane)||c.ts<=0
            ||!matches!(c.status.as_str(),"working"|"done"|"blocked"|"needs_human"|"failed"|"expired"){
            errors+=1;
            let key=format!("error/row{}",errors);
            if !latest.contains_key(&key){order.push(key.clone());}
            latest.insert(key,Checkin{agent:"error".into(),lane:format!("row{}",errors),
                status:"failed".into(),note:"bad row".into(),ts:c.ts.max(1),seq:c.seq});
            continue;}
        // length-prefixed key: a/b + c != a + b/c (no manufactured merge)
        let key=format!("{}:{}/{}:{}",c.agent.len(),c.agent,c.lane.len(),c.lane);
        if !latest.contains_key(&key){order.push(key.clone());}
        // seq is authority when present; legacy rows fall back to ts.
        // Replay/out-of-order older rows never resurrect a lane.
        let replace=match latest.get(&key){None=>true,Some(old)=>
            if c.seq>0||old.seq>0{c.seq>old.seq}else{c.ts>=old.ts}};
        if replace{latest.insert(key,c);}
    }
    if order.is_empty(){errors+=1;
        return (vec![Checkin{agent:"error".into(),lane:"no-data".into(),
            status:"failed".into(),note:"no data".into(),ts:1,seq:0}],errors);}
    (order.iter().map(|k|latest[k].clone()).collect(),errors)
}
fn atomic_write(path:&str,bytes:&[u8]){
    let tmp=format!("{}.tmp{}",path,std::process::id());
    fs::write(&tmp,bytes).expect("write tmp gif");
    fs::rename(&tmp,path).expect("rename gif");}

fn now_arg(s:Option<&String>)->i64{
    s.and_then(|v|v.parse().ok()).unwrap_or_else(||
        SystemTime::now().duration_since(UNIX_EPOCH).map(|d|d.as_secs() as i64).unwrap_or(0))
}

// Micro-stack append: header frame + changed-cell frame, disposal=1,
// inserted before trailer. Returns false if full render is required.
// Frame-0 honesty: micro-stack ONLY when triage (counts + header color)
// is identical to frame 0's baked signature, so frame 0 triage is still
// current; any triage change compacts and frame 0 becomes current.
// At scale the changed lane may live inside a summary cell: repaint that
// summary. Positions/geometry moved = compact. Growth is two partial
// frames, bounded by the display cap, never by fleet size; compaction
// rewrites the whole (cap-bounded) file instead of growing it.
fn append_mode(in_path:&str,gif_path:&str,agent:&str,lane:&str,now:i64,t:&Theme)->bool{
    let (cells,errors)=load_cells_err(in_path);
    let disp=display_cells(&cells,now);
    let (min_cw,min_w)=min_geometry(&disp,&cells,now,errors,t);
    let g=geometry(disp.len(),t,min_cw,min_w);
    let tt=themed(t,&g);
    let idx=match disp.iter().position(|d|
        d.members.iter().any(|(a,l)|a==agent&&l==lane)){
        Some(i)=>i, None=>return false,
    };
    let mut gif=match fs::read(gif_path){Ok(g)=>g,Err(_)=>return false};
    if gif.len()<14||&gif[0..6]!=b"GIF89a"||*gif.last().unwrap()!=0x3B{return false;}
    // Urgency order is baked into cell positions. If this check-in moved
    // any cell identity (or geometry), partials would paint wrong cells.
    let csig=cells_sig(&disp,&g);
    if !gif.windows(csig.len()).any(|w|w==csig.as_bytes()){
        eprintln!("append: triage order changed, full render (compaction)");
        return false;}
    let tsig=triage_sig(&cells,now,errors);
    if !gif.windows(tsig.len()).any(|w|w==tsig.as_bytes()){
        eprintln!("append: triage changed, full render (compaction) so frame 0 stays current");
        return false;}
    let max_bytes:usize=std::env::var("FLEET_COMPACT_BYTES").ok().and_then(|v|v.parse().ok()).unwrap_or(262144);
    let max_frames:usize=std::env::var("FLEET_COMPACT_FRAMES").ok().and_then(|v|v.parse().ok()).unwrap_or(128);
    let frames=gif.windows(2).filter(|w|*w==[0x21,0xF9]).count();
    if gif.len()>max_bytes||frames>max_frames{
        eprintln!("append: auto-compact ({}B {} frames), full render",gif.len(),frames);
        return false;}
    if gif.len()<13+48||(0..15).any(|i|gif[13+i*3..16+i*3]!=t.palette[i]){return false;}
    let width=u16::from_le_bytes([gif[6],gif[7]]) as usize;
    let height=u16::from_le_bytes([gif[8],gif[9]]) as usize;
    if width!=g.width||height!=g.height{return false;}
    // triage unchanged => summary counts unchanged too; repaint only the
    // changed lane's cell (its summary cell when folded)
    let paint:Vec<usize>=vec![idx];
    let before=gif.len();
    gif.pop(); // trailer
    let mut added=0usize;
    if g.header>0{let head=header_pixels_err(&cells,width,now,&tt,errors);
        write_frame(&mut gif,0,0,width,g.header,&head,1,30);added+=1;}
    for &i in &paint{
        let x0=g.gap+(i%g.cols)*(g.cw+g.gap);
        let y0=g.header+g.gap+(i/g.cols)*(g.ch+g.gap);
        if x0+g.cw>width||y0+g.ch>height{return false;}
        let cell=cell_pixels_n(&disp[i].c,i,now,0,&tt,disp[i].count,disp[i].summary);
        write_frame(&mut gif,x0,y0,g.cw,g.ch,&cell,1,30);added+=1;}
    gif.push(0x3B);
    atomic_write(gif_path,&gif);
    let k=counts(&cells,now);
    let x0=g.gap+(idx%g.cols)*(g.cw+g.gap);
    let y0=g.header+g.gap+(idx/g.cols)*(g.ch+g.gap);
    println!("append cell={} ({}/{}) at {},{} frames=+{} bytes_added={} total={} display={} triage=!{} F{} B{} W{} D{} S{} X{}",
        idx+1,agent,lane,x0,y0,added,gif.len()-before,gif.len(),disp.len(),
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale,k.expired);
    true
}

// ---- Human-first default rendering (FLEET_MICRO=1 = old grid exactly) ----
// Canvas ~400px wide for phones. Header counts are exact and never clipped:
// the canvas widens past 400 only if a count makes a header line longer.
// Dogfood 2026-12-20: header WORKING = fresh only (stale shown apart,
// so header counts sum to the rows a human counts); the status word is
// NOT repeated per row (shape+color+band order+legend carry it) -- that
// column cost 120px and truncated lane names (DOCKER-TAILS..). Freed
// width shows the full lane + waiting age, and needs/failed rows get an
// ask line from the note (the decision, not just who). Named rows cap 18,
// exception-first; each band's remainder is one "+N MORE <WORD>" summary
// row, so every lane is accounted for in exact counts. Done is one row.
fn micro_mode()->bool{std::env::var("FLEET_MICRO").map(|v|v=="1").unwrap_or(false)}
const HUMAN_W:usize=400;
const HUMAN_NAMED_CAP:usize=18;
const ROW_H:usize=20; const ROW_PITCH:usize=22; const ROW_MARGIN:usize=8;
const HUMAN_HEADER_H:usize=72; const LEGEND_H:usize=56;
const WORD_X:usize=42; // shape zone, then lane/ask text (no status-word column)
#[derive(Clone,Copy,PartialEq)]
enum Band{Needs,Failed,Blocked,Stale,Expired,Working,Done}
impl Band{
    fn word(self)->&'static str{match self{
        Band::Needs=>"NEEDS YOU",Band::Failed=>"FAILED",Band::Blocked=>"BLOCKED",
        Band::Stale=>"STALE",Band::Expired=>"EXPIRED",Band::Working=>"WORKING",Band::Done=>"DONE"}}
    fn color(self)->u8{match self{ // palette: needs failed blocked stalled working done
        Band::Needs=>5,Band::Failed=>6,Band::Blocked=>4,
        Band::Stale=>7,Band::Expired=>7,Band::Working=>2,Band::Done=>3}}
}
#[derive(Clone)]
struct HRow{band:Band,label:String,count:usize,summary:bool,
    members:Vec<(String,String)>,c:Checkin,age:String,note_row:bool}
fn trunc_label(full:&str,avail:usize)->String{
    if full.chars().count()<=avail{full.to_string()}
    else{let cut:String=full.chars().take(avail.saturating_sub(2)).collect();
        format!("{}..",cut.trim_end_matches(['-','/','.','_',' ']))}}
fn lane_label(c:&Checkin,width:usize)->String{
    // reserve 5 chars right for the age (" 154M" / " 3D")
    let avail=(width.saturating_sub(ROW_MARGIN+WORD_X))/12-5;
    trunc_label(&format!("{}/{}",c.agent,c.lane).to_ascii_uppercase(),avail)}
fn age_label(now:i64,ts:i64)->String{
    let m=((now-ts).max(0))/60;
    if m<60{format!("{}M",m)}else if m<2880{format!("{}H",m/60)}
    else{format!("{}D",m/1440)}}
fn ask_label(note:&str,width:usize)->String{
    // The decision, in-frame: prefer the explicit TAP: ask, else the note.
    let lower=note.to_ascii_lowercase();
    let start=lower.find("tap:").map(|i|i+4)
        .or_else(||lower.find(" tap ").map(|i|i+5)).unwrap_or(0);
    let mut clean=String::new();
    for ch in note[start..].chars(){
        let u=ch.to_ascii_uppercase();
        let c=if u.is_ascii_alphanumeric()||" -/.:+>".contains(u){u}else{' '};
        if c!=' '||!clean.ends_with(' '){clean.push(c);}}
    let clean=clean.trim().to_string();
    if clean.is_empty(){return String::new();}
    let avail=(width.saturating_sub(ROW_MARGIN+WORD_X))/12;
    if clean.chars().count()<=avail{clean}
    else{let cut:String=clean.chars().take(avail.saturating_sub(2)).collect();
        let cut=match cut.rfind(' '){Some(i) if i+6>=avail=>&cut[..i],_=>&cut};
        format!("{}..",cut.trim_end())}}
fn human_rows(cells:&[Checkin],now:i64,width:usize)->Vec<HRow>{
    let sorted=sorted_cells(cells,now);
    let mut bands:[Vec<Checkin>;7]=Default::default();
    for c in sorted{bands[rank(&c,now) as usize].push(c);}
    let band_of=[Band::Needs,Band::Failed,Band::Blocked,Band::Stale,Band::Expired,Band::Working];
    let names=[("needs-more","needs_human"),("failed-more","failed"),
        ("blocked-more","blocked"),("stale-more","stale working"),
        ("expired-more","expired"),("working-more","working")];
    let candidates:usize=bands[..6].iter().map(|b|b.len()).sum();
    let mut quota=[0usize;6];
    if candidates<=HUMAN_NAMED_CAP{
        for b in 0..6{quota[b]=bands[b].len();}
    }else{
        // Exception-first weighted round-robin (needs x3, failed/blocked
        // x2), then stale, then fresh working: a working row never
        // displaces a folded exception. Summary rows preserve the rest.
        let mut budget=HUMAN_NAMED_CAP;
        for cycle in [&[0usize,0,0,1,1,2,2][..],&[3,4][..],&[5][..]]{
            while budget>0{
                let mut progressed=false;
                for &b in cycle{
                    if budget==0{break;}
                    if quota[b]<bands[b].len(){quota[b]+=1;budget-=1;progressed=true;}}
                if !progressed{break;}}}}
    let mut out:Vec<HRow>=Vec::new();
    for b in 0..6{
        if bands[b].is_empty(){continue;}
        // Exception bands: newest exception is ALWAYS named (a fresh
        // escalation must not fold), then oldest waiting. Other bands:
        // oldest first. Display order inside a band = identity, so a
        // check-in does not move its own row (append stays a repaint).
        let mut by_age=bands[b].clone();
        by_age.sort_by(|x,y|x.ts.cmp(&y.ts).then(x.agent.cmp(&y.agent)).then(x.lane.cmp(&y.lane)));
        let q=quota[b].min(by_age.len());
        let (mut vis,fold)=if b<=2&&q>0&&q<by_age.len(){
            let mut idx:Vec<usize>=vec![by_age.len()-1];
            let mut i=0usize;
            while idx.len()<q{idx.push(i);i+=1;}
            idx.sort_unstable();
            (idx.iter().map(|&i|by_age[i].clone()).collect::<Vec<_>>(),
             (0..by_age.len()).filter(|i|!idx.contains(i))
                .map(|i|by_age[i].clone()).collect::<Vec<_>>())
        }else{
            let (v,f)=by_age.split_at(q);
            (v.to_vec(),f.to_vec())};
        // Exceptions: oldest waiting first (who has waited longest is the
        // priority signal; alphabetical buried it). Others: identity order.
        if b>2{vis.sort_by(|x,y|x.agent.cmp(&y.agent).then(x.lane.cmp(&y.lane)));}
        for c in vis{
            let ask=if b<=1{ask_label(&c.note,width)}else{String::new()};
            out.push(HRow{band:band_of[b],
                label:lane_label(&c,width),count:1,summary:false,
                members:vec![(c.agent.clone(),c.lane.clone())],
                age:age_label(now,c.ts),note_row:false,c:c.clone()});
            if !ask.is_empty(){
                out.push(HRow{band:band_of[b],label:ask,
                    count:0,summary:false,members:Vec::new(),age:String::new(),
                    note_row:true,c});}}
        if !fold.is_empty(){
            let oldest=fold.iter().map(|c|c.ts).min().unwrap();
            let d=summary(&fold,names[b].0,names[b].1,oldest);
            let more_word=if b==0{"NEED YOU"}else{band_of[b].word()};
            out.push(HRow{band:band_of[b],
                label:format!("+{} MORE {}",fold.len(),more_word),
                count:fold.len(),summary:true,members:d.members,
                age:age_label(now,oldest),note_row:false,c:d.c});}}
    if !bands[6].is_empty(){
        let newest=bands[6].iter().map(|c|c.ts).max().unwrap();
        let d=summary(&bands[6],"done","done",newest);
        let n=bands[6].len();
        out.push(HRow{band:Band::Done,
            label:format!("DONE {} {}",n,if n==1{"LANE"}else{"LANES"}),
            count:n,summary:true,members:d.members,age:String::new(),
            note_row:false,c:d.c});}
    out}
fn human_header_lines(cells:&[Checkin],now:i64,errors:usize)->(String,String,String){
    let k=counts(cells,now);
    let newest=cells.iter().map(|c|c.ts).max().unwrap_or(0);
    let unknown=cells.iter().filter(|c|!matches!(c.status.as_str(),
        "working"|"done"|"blocked"|"needs_human"|"failed"|"expired")).count();
    let no_data=cells.is_empty()||(errors>0&&cells.iter().all(|c|
        c.agent=="error"&&c.lane=="no-data"));
    let line1=if no_data{"NO DATA".into()}
        else if k.needs>0{format!("{} NEED{} YOU",k.needs,if k.needs==1{"S"}else{""})}
        else if k.failed>0{format!("{} FAILED",k.failed)}
        else if k.blocked>0{format!("{} BLOCKED",k.blocked)}
        else if k.stale>0{format!("{} STALE",k.stale)}
        else if k.expired>0{format!("{} EXPIRED",k.expired)}
        else if k.working>0{format!("{} WORKING",k.working)}
        else if k.done>0{"ALL DONE".into()}
        else{"NO DATA".into()};
    let mut t2:Vec<String>=Vec::new();
    if k.failed>0{t2.push(format!("{} FAILED",k.failed));}
    t2.push(format!("{} BLOCKED",k.blocked));
    t2.push(format!("{} WORKING",k.working-k.stale)); // fresh only; stale apart below
    let mut t3:Vec<String>=vec![format!("{} DONE",k.done)];
    if k.stale>0{t3.push(format!("{} STALE",k.stale));}
    if k.expired>0{t3.push(format!("{} EXPIRED",k.expired));}
    if errors>0{t3.push(format!("ERRORS {}",errors));}
    if unknown>0{t3.push(format!("UNKNOWN {}",unknown));}
    if !no_data&&newest>now+300{t3.push("FUTURE DATA".into());}
    else if !no_data&&newest>0&&now-newest>3600{t3.push("DATA OLD".into());}
    t3.push(format!("{:02}:{:02}Z",(now.div_euclid(3600)).rem_euclid(24),
        (now.div_euclid(60)).rem_euclid(60)));
    (line1,t2.join("  "),t3.join("  "))}
fn text_w(text:&str,scale:usize)->usize{
    let n=text.chars().count();
    if n==0{0}else{n*6*scale-scale}} // advance 6*scale, glyph 5*scale
struct HLayout{width:usize,height:usize,header_h:usize,legend_y:usize,
    rows:Vec<HRow>,rows_y:Vec<usize>,lines:(String,String,String)}
fn human_layout(cells:&[Checkin],now:i64,errors:usize,t:&Theme)->HLayout{
    let lines=human_header_lines(cells,now,errors);
    // Exact counts never clip: widen past 400 only as far as a line needs.
    let width=HUMAN_W.max(24+text_w(&lines.0,3))
        .max(24+text_w(&lines.1,2)).max(24+text_w(&lines.2,2));
    let rows=human_rows(cells,now,width);
    let header_h=if t.header_show{HUMAN_HEADER_H}else{0};
    let rows_top=header_h+8;
    let rows_y:Vec<usize>=(0..rows.len()).map(|i|rows_top+i*ROW_PITCH).collect();
    let rows_h=if rows.is_empty(){0}else{rows.len()*ROW_PITCH-ROW_PITCH+ROW_H};
    let legend_y=rows_top+rows_h+8;
    HLayout{width,height:legend_y+LEGEND_H,header_h,legend_y,rows,rows_y,lines}}
fn human_sig(l:&HLayout)->String{ // layout identity; mode-distinct from micro sigs
    let mut h:u64=0xcbf29ce484222325;
    for b in format!("human {}x{} h{};",l.width,l.height,l.header_h).bytes(){
        h^=b as u64;h=h.wrapping_mul(0x100000001b3);}
    for r in &l.rows{
        for b in format!("{}:{}:{}:{};",r.band.word(),r.count,r.summary,
            if r.note_row{&r.label}else{""}).bytes(){
            h^=b as u64;h=h.wrapping_mul(0x100000001b3);}
        for (a,lane) in &r.members{
            for b in format!("{}/{};",a,lane).bytes(){
                h^=b as u64;h=h.wrapping_mul(0x100000001b3);}}}
    format!("fleet-human:{:016x}",h)}

fn draw_text(px:&mut [u8],w:usize,text:&str,x:usize,y:usize,scale:usize,color:u8){
    for (i,ch) in text.chars().enumerate(){
        draw_glyph(px,w,ch,x+i*6*scale,y,scale,color);}}
fn fill_rect(px:&mut [u8],w:usize,x:usize,y:usize,rw:usize,rh:usize,color:u8){
    let h=if w>0{px.len()/w}else{0};
    for yy in y..(y+rh).min(h){for xx in x..(x+rw).min(w){px[yy*w+xx]=color;}}}
fn rect_border(px:&mut [u8],w:usize,x:usize,y:usize,rw:usize,rh:usize,color:u8){
    if rw==0||rh==0{return;}
    fill_rect(px,w,x,y,rw,1,color);fill_rect(px,w,x,y+rh-1,rw,1,color);
    fill_rect(px,w,x,y,1,rh,color);fill_rect(px,w,x+rw-1,y,1,rh,color);}
// Shape language in a 20x14 zone at (x,y): color is never the only signal.
fn draw_shape(px:&mut [u8],w:usize,band:Band,x:usize,y:usize,ink:u8){
    match band{
        Band::Needs=>{ // double frame + '!' (waiting on YOU)
            rect_border(px,w,x,y,20,14,ink);
            rect_border(px,w,x+2,y+2,16,10,ink);
            draw_glyph(px,w,'!',x+5,y+2,2,ink);}
        Band::Failed=>{ // X
            for i in 0..12{
                fill_rect(px,w,x+4+i,y+1+i,2,2,ink);
                fill_rect(px,w,x+14-i,y+1+i,2,2,ink);}}
        Band::Blocked=>{ // pause bars (waiting on someone else)
            fill_rect(px,w,x+5,y+2,3,10,ink);
            fill_rect(px,w,x+12,y+2,3,10,ink);}
        Band::Stale=>{ // dotted frame + clock hands
            for xx in x..x+20{if (xx+y)%2==0{
                fill_rect(px,w,xx,y,1,1,ink);fill_rect(px,w,xx,y+13,1,1,ink);}}
            for yy in y..y+14{if (x+yy)%2==0{
                fill_rect(px,w,x,yy,1,1,ink);fill_rect(px,w,x+19,yy,1,1,ink);}}
            fill_rect(px,w,x+9,y+3,2,5,ink);
            fill_rect(px,w,x+9,y+7,5,2,ink);}
        Band::Expired=>{ // framed X: heartbeat ended, not done
            rect_border(px,w,x,y,20,14,ink);
            for i in 0..8{fill_rect(px,w,x+6+i,y+3+i,2,2,ink);
                fill_rect(px,w,x+13-i,y+3+i,2,2,ink);}}
        Band::Working=>{ // play triangle
            for i in 0..6{fill_rect(px,w,x+5+i,y+1+i,2,12-2*i,ink);}}
        Band::Done=>{ // check mark
            for i in 0..6{fill_rect(px,w,x+3+i,y+7+i,2,2,ink);}
            for i in 0..10{fill_rect(px,w,x+8+i,y+12-i,2,2,ink);}}
    }}
fn human_header_pixels(l:&HLayout,cells:&[Checkin],now:i64,errors:usize,t:&Theme)->Vec<u8>{
    if l.header_h==0{return Vec::new();}
    let (any_red,any_amber)=header_state(cells,now,errors);
    let head=if any_red{12}else if any_amber{13}else{14};
    let ink=text_on(head,t);
    let mut px=vec![head;l.width*l.header_h];
    draw_text(&mut px,l.width,&l.lines.0,12,9,3,ink);   // headline, scale 3
    draw_text(&mut px,l.width,&l.lines.1,12,34,2,ink);
    draw_text(&mut px,l.width,&l.lines.2,12,52,2,ink);
    px}
fn human_row_pixels(l:&HLayout,row:&HRow,frame:usize,t:&Theme)->Vec<u8>{
    let mut fill=row.band.color();
    if frame%2==1&&row.band==Band::Working&&!row.note_row{fill=8;} // pulse
    // No needs-you flash inversion: it made the decision text unreadable
    // half the loop (dogfood). Urgency is header+order+shape, steady.
    let ink=text_on(fill,t);
    let mut px=vec![0u8;l.width*ROW_H];
    fill_rect(&mut px,l.width,ROW_MARGIN,0,l.width-2*ROW_MARGIN,ROW_H,fill);
    rect_border(&mut px,l.width,ROW_MARGIN,0,l.width-2*ROW_MARGIN,ROW_H,10);
    if !row.note_row{draw_shape(&mut px,l.width,row.band,ROW_MARGIN+6,3,ink);}
    draw_text(&mut px,l.width,&row.label,WORD_X,5,2,ink);
    if !row.age.is_empty(){
        let ax=l.width-ROW_MARGIN-4-text_w(&row.age,2);
        draw_text(&mut px,l.width,&row.age,ax,5,2,ink);}
    px}
fn human_legend_pixels(l:&HLayout)->Vec<u8>{
    // Chip (actual theme color) + word, two scale-2 lines: color names
    // would lie under light/colorblind themes, chips never do.
    let mut px=vec![0u8;l.width*LEGEND_H];
    fill_rect(&mut px,l.width,ROW_MARGIN,0,l.width-2*ROW_MARGIN,1,10);
    let lines:Vec<Vec<Band>>=vec![vec![Band::Needs,Band::Failed,Band::Blocked],
               vec![Band::Stale,Band::Expired],
               vec![Band::Working,Band::Done]];
    for (li,line) in lines.iter().enumerate(){
        let y=6+li*16;
        let mut x=12usize;
        for band in line.iter().copied(){
            fill_rect(&mut px,l.width,x,y,14,12,band.color());
            rect_border(&mut px,l.width,x,y,14,12,10);
            draw_text(&mut px,l.width,band.word(),x+18,y+1,2,1);
            x+=18+text_w(band.word(),2)+18;}}
    px}
fn blit(dst:&mut [u8],width:usize,src:&[u8],src_h:usize,y0:usize){
    if src_h==0{return;}
    dst[y0*width..(y0+src_h)*width].copy_from_slice(src);}
fn human_full_render(in_path:&str,out_path:&str,now:i64,t:&Theme){
    let (cells,errors)=load_cells_err(in_path);
    let l=human_layout(&cells,now,errors,t);
    let (any_red,any_amber)=header_state(&cells,now,errors);
    let mut gif:Vec<u8>=Vec::new();
    gif.extend_from_slice(b"GIF89a");
    gif.extend_from_slice(&(l.width as u16).to_le_bytes());
    gif.extend_from_slice(&(l.height as u16).to_le_bytes());
    gif.extend_from_slice(&[0xF3,0,0]);
    for p in t.palette{gif.extend_from_slice(&p);}
    gif.extend_from_slice(&[0x21,0xFF,11]); gif.extend_from_slice(b"NETSCAPE2.0");
    gif.extend_from_slice(&[3,1,0,0,0]);
    // No micro sigs here: a FLEET_MICRO=1 append on this file compacts.
    for sig in [human_sig(&l),triage_sig(&cells,now,errors)]{
        gif.extend_from_slice(&[0x21,0xFE,sig.len() as u8]);
        gif.extend_from_slice(sig.as_bytes()); gif.push(0);}
    // Frame 0 is the whole story (static thumbnail / animation off), held
    // longest; later frames only pulse working rows.
    // Frame 0 full; frames 1-3 are delta sub-rects (only pulse rows
    // change), disposal=1. Same pixels, far fewer bytes (v1.2).
    for frame in 0..4{
        if frame==0{
            let mut px=vec![0u8;l.width*l.height];
            blit(&mut px,l.width,&human_header_pixels(&l,&cells,now,errors,t),l.header_h,0);
            for (i,row) in l.rows.iter().enumerate(){
                blit(&mut px,l.width,&human_row_pixels(&l,row,frame,t),ROW_H,l.rows_y[i]);}
            blit(&mut px,l.width,&human_legend_pixels(&l),LEGEND_H,l.legend_y);
            write_frame(&mut gif,0,0,l.width,l.height,&px,1,120);
        }else{
            let changed:Vec<usize>=l.rows.iter().enumerate()
                .filter(|(_,r)|r.band==Band::Working)
                .map(|(i,_)|i).collect();
            if changed.is_empty(){
                // 1x1 no-op frame keeps timing/loop shape
                write_frame(&mut gif,l.width-1,l.height-1,1,1,&[0],1,50);
            }else{
                // One delta frame: bounding box of changed rows only.
                let y0=l.rows_y[changed[0]];
                let y1=l.rows_y[*changed.last().unwrap()]+ROW_H;
                let mut px=vec![0u8;l.width*(y1-y0)];
                for i in changed{
                    let row_px=human_row_pixels(&l,&l.rows[i],frame,t);
                    let off=(l.rows_y[i]-y0)*l.width;
                    px[off..off+l.width*ROW_H].copy_from_slice(&row_px);
                }
                // Unchanged rows inside bbox: repaint from frame-0 pixels
                // would need full canvas; instead fill gaps with bg+rows.
                for (i,row) in l.rows.iter().enumerate(){
                    if l.rows_y[i]>=y0&&l.rows_y[i]<y1&&row.band!=Band::Working{
                        let row_px=human_row_pixels(&l,row,0,t);
                        let off=(l.rows_y[i]-y0)*l.width;
                        px[off..off+l.width*ROW_H].copy_from_slice(&row_px);
                    }
                }
                write_frame(&mut gif,0,y0,l.width,y1-y0,&px,1,50);
            }
        }
    }
    gif.push(0x3B);
    atomic_write(out_path,&gif);
    let k=counts(&cells,now);
    println!("cells={} display={} {}x{} frames=4 bytes={} red={} amber={} errors={} as_of={} triage=!{} F{} B{} W{} D{} S{} X{}",
        cells.len(),l.rows.len(),l.width,l.height,gif.len(),any_red,any_amber,errors,now,
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale,k.expired);
    if std::env::var("FLEET_VERBOSE").is_ok(){
        for r in l.rows.iter().filter(|r|!r.note_row){println!("{}/{} {} age={}s x{} {}",
            r.c.agent,r.c.lane,r.c.status,now-r.c.ts,r.count,r.c.note);}}}
fn human_append_mode(in_path:&str,gif_path:&str,agent:&str,lane:&str,now:i64,t:&Theme)->bool{
    let (cells,errors)=load_cells_err(in_path);
    let l=human_layout(&cells,now,errors,t);
    let idx=match l.rows.iter().position(|r|
        r.members.iter().any(|(a,ln)|a==agent&&ln==lane)){
        Some(i)=>i,None=>return false};
    let mut gif=match fs::read(gif_path){Ok(g)=>g,Err(_)=>return false};
    if gif.len()<14||&gif[0..6]!=b"GIF89a"||*gif.last().unwrap()!=0x3B{return false;}
    // Row positions are baked in. Identity/order/geometry/mode moved, or
    // triage moved: partials would paint wrong rows or stale frame-0
    // counts, so compact. Same triage + same layout: repaint the whole
    // header (timestamp/warning tokens stay current) + the changed row
    // (its summary/done row when folded). Legend is theme-static and the
    // palette check below pins it, so it needs no repaint.
    let hsig=human_sig(&l);
    if !gif.windows(hsig.len()).any(|w|w==hsig.as_bytes()){
        eprintln!("append: human layout/order changed, full render (compaction)");
        return false;}
    let tsig=triage_sig(&cells,now,errors);
    if !gif.windows(tsig.len()).any(|w|w==tsig.as_bytes()){
        eprintln!("append: triage changed, full render (compaction) so frame 0 stays current");
        return false;}
    let max_bytes:usize=std::env::var("FLEET_COMPACT_BYTES").ok().and_then(|v|v.parse().ok()).unwrap_or(262144);
    let max_frames:usize=std::env::var("FLEET_COMPACT_FRAMES").ok().and_then(|v|v.parse().ok()).unwrap_or(128);
    let frames=gif.windows(2).filter(|w|*w==[0x21,0xF9]).count();
    if gif.len()>max_bytes||frames>max_frames{
        eprintln!("append: auto-compact ({}B {} frames), full render",gif.len(),frames);
        return false;}
    if gif.len()<13+48||(0..15).any(|i|gif[13+i*3..16+i*3]!=t.palette[i]){return false;}
    let width=u16::from_le_bytes([gif[6],gif[7]]) as usize;
    let height=u16::from_le_bytes([gif[8],gif[9]]) as usize;
    if width!=l.width||height!=l.height{return false;}
    let before=gif.len();
    gif.pop(); // trailer
    let mut added=0usize;
    if l.header_h>0{
        let head=human_header_pixels(&l,&cells,now,errors,t);
        write_frame(&mut gif,0,0,l.width,l.header_h,&head,1,30);added+=1;}
    let row=human_row_pixels(&l,&l.rows[idx],0,t);
    write_frame(&mut gif,0,l.rows_y[idx],l.width,ROW_H,&row,1,30);added+=1;
    gif.push(0x3B);
    atomic_write(gif_path,&gif);
    let k=counts(&cells,now);
    println!("append cell={} ({}/{}) at 0,{} frames=+{} bytes_added={} total={} display={} triage=!{} F{} B{} W{} D{} S{} X{}",
        idx+1,agent,lane,l.rows_y[idx],added,gif.len()-before,gif.len(),l.rows.len(),
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale,k.expired);
    true}

fn main(){
    let mut args:Vec<String>=std::env::args().collect();
    let mut theme_spec:Option<String>=None;
    if let Some(i)=args.iter().position(|a|a=="--theme"){
        theme_spec=args.get(i+1).cloned(); args.drain(i..(i+2).min(args.len()));}
    let theme=load_theme(theme_spec);
    if args.get(1).map(|s|s.as_str())==Some("print-theme"){print_theme(&theme);return;}
    // append mode: fleet-gif append [jsonl] [gif] <agent> <lane> [now]
    if args.get(1).map(|s|s.as_str())==Some("append"){
        let in_path=args.get(2).map(|s|s.as_str()).unwrap_or("checkins.jsonl");
        let gif_path=args.get(3).map(|s|s.as_str()).unwrap_or("fleet.gif");
        let agent=args.get(4).map(|s|s.as_str()).unwrap_or("");
        let lane=args.get(5).map(|s|s.as_str()).unwrap_or("");
        let now=now_arg(args.get(6));
        if micro_mode(){
            if append_mode(in_path,gif_path,agent,lane,now,&theme){return;}
            full_render(in_path,gif_path,now,&theme);
        }else{
            if human_append_mode(in_path,gif_path,agent,lane,now,&theme){return;}
            human_full_render(in_path,gif_path,now,&theme);
        }
        return;
    }
    let in_path=args.get(1).map(|s|s.as_str()).unwrap_or("checkins.jsonl");
    let out_path=args.get(2).map(|s|s.as_str()).unwrap_or("fleet.gif");
    let now=now_arg(args.get(3));
    if micro_mode(){full_render(in_path,out_path,now,&theme);}
    else{human_full_render(in_path,out_path,now,&theme);}
}

fn full_render(in_path:&str,out_path:&str,now:i64,t:&Theme){
    let (cells,errors)=load_cells_err(in_path);
    let disp=display_cells(&cells,now);
    let (min_cw,min_w)=min_geometry(&disp,&cells,now,errors,t);
    let g=geometry(disp.len(),t,min_cw,min_w);
    let tt=themed(t,&g);
    let (COLS,CW,CH,GAP,HEADER)=(g.cols,g.cw,g.ch,g.gap,g.header);
    let (width,height)=(g.width,g.height);
    // geometry caps at MAX_DIM unless exact header counts need wider
    // (counts are bounded by input lines, so this cannot wrap u16)
    let palette=t.palette;
    let (any_red,any_amber)=header_state(&cells,now,errors);
    let mut gif:Vec<u8>=Vec::new();
    gif.extend_from_slice(b"GIF89a");
    gif.extend_from_slice(&(width as u16).to_le_bytes());
    gif.extend_from_slice(&(height as u16).to_le_bytes());
    gif.extend_from_slice(&[0xF3,0,0]);
    for p in palette{gif.extend_from_slice(&p);}
    gif.extend_from_slice(&[0x21,0xFF,11]); gif.extend_from_slice(b"NETSCAPE2.0");
    gif.extend_from_slice(&[3,1,0,0,0]);
    // signature comments: append micro-stacks only if cell identities,
    // geometry AND triage (counts+header color) all match frame 0
    for sig in [order_sig(&disp),cells_sig(&disp,&g),
                triage_sig(&cells,now,errors)]{
        gif.extend_from_slice(&[0x21,0xFE,sig.len() as u8]);
        gif.extend_from_slice(sig.as_bytes()); gif.push(0);}
    // Frame 0 is the whole story (static thumbnail / animation off):
    // header counts + urgency-sorted cells, steady (no pulse/flash inversion),
    // held longest. Later frames only reinforce (pulse/flash). Append
    // preserves this: same-triage micro-stack, triage change compacts.
    for frame in 0..4{
        let mut px=vec![0u8;width*height];
        let head=header_pixels_err(&cells,width,now,&tt,errors);
        px[..width*HEADER].copy_from_slice(&head);
        for (i,d) in disp.iter().enumerate(){
            let cell=cell_pixels_n(&d.c,i,now,frame,&tt,d.count,d.summary);
            let x0=GAP+(i%COLS)*(CW+GAP); let y0=HEADER+GAP+(i/COLS)*(CH+GAP);
            for y in 0..CH{
                px[(y0+y)*width+x0..(y0+y)*width+x0+CW]
                    .copy_from_slice(&cell[y*CW..(y+1)*CW]);
            }
        }
        write_frame(&mut gif,0,0,width,height,&px,1,if frame==0{120}else{50});
    }
    gif.push(0x3B);
    atomic_write(out_path,&gif);
    let k=counts(&cells,now);
    println!("cells={} display={} {}x{} frames=4 bytes={} red={} amber={} errors={} as_of={} triage=!{} F{} B{} W{} D{} S{} X{}",
        cells.len(),disp.len(),width,height,gif.len(),any_red,any_amber,errors,now,
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale,k.expired);
    if std::env::var("FLEET_VERBOSE").is_ok(){for d in &disp{println!("{}/{} {} age={}s x{} {}",d.c.agent,d.c.lane,d.c.status,now-d.c.ts,d.count,d.c.note);}}
}
