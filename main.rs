// fleet-gif: zero-dependency Rust. JSONL checkins -> tiny animated GIF89a.
// Usage: fleet-gif [checkins.jsonl] [out.gif] [now_epoch]          (full render / compaction)
//        fleet-gif append [checkins.jsonl] [fleet.gif] <agent> <lane> [now_epoch]
//          micro-stack: append only header + changed-cell sub-rectangle frames
//          (disposal=1, keep previous) before the GIF trailer. No full redraw.
//          Falls back to full render if the cell does not fit the existing canvas.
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
        "working" if now-c.ts>900=>3, "working"=>4, "done"=>5, _=>1}}
fn sorted_cells(cells:&[Checkin],now:i64)->Vec<Checkin>{
    let mut v=cells.to_vec();
    // identity order inside a band: a check-in must not move its own cell
    // (append stays micro); age is shown by stale band + ticks, not position.
    v.sort_by(|a,b|rank(a,now).cmp(&rank(b,now))
        .then(a.agent.cmp(&b.agent)).then(a.lane.cmp(&b.lane)));
    v}
#[derive(Clone)]
struct Disp{c:Checkin,count:usize} // count>1 = collapsed summary cell
// Scale: past 24 lanes, done collapses to one summary cell (exceptions and
// working stay individual); past 60 display cells, excess fresh working
// collapses too. needs/failed/blocked/stale are NEVER collapsed.
fn display_cells(cells:&[Checkin],now:i64)->Vec<Disp>{
    let sorted=sorted_cells(cells,now);
    if sorted.len()<=24{return sorted.into_iter().map(|c|Disp{c,count:1}).collect();}
    let mut out:Vec<Disp>=Vec::new(); let mut done:Vec<Checkin>=Vec::new();
    for c in sorted{ if c.status=="done"{done.push(c);} else {out.push(Disp{c,count:1});} }
    if out.len()>59{
        let excess=out.split_off(59);
        let (mut keep,mut fold)=(Vec::new(),Vec::new());
        for d in excess{ if d.c.status=="working"&&now-d.c.ts<=900{fold.push(d);}else{keep.push(d);} }
        out.extend(keep);
        if !fold.is_empty(){let n=fold.len();let mut c=fold[0].c.clone();
            c.agent="fleet".into();c.lane="working-more".into();
            c.note=format!("{} working collapsed",n);out.push(Disp{c,count:n});}
    }
    if !done.is_empty(){let n=done.len();let mut c=done[0].clone();
        c.agent="fleet".into();c.lane="done".into();
        c.note=format!("{} done collapsed",n);out.push(Disp{c,count:n});}
    out}
fn order_sig(disp:&[Disp])->String{ // FNV-1a over display identity+count
    let mut h:u64=0xcbf29ce484222325;
    for d in disp{for b in format!("{}/{}:{};",d.c.agent,d.c.lane,d.count).bytes(){
        h^=b as u64;h=h.wrapping_mul(0x100000001b3);}}
    format!("fleet-order:{:016x}",h)}
#[derive(Default,Clone,Copy)]
struct Counts{needs:usize,failed:usize,blocked:usize,working:usize,done:usize,stale:usize}
fn counts(cells:&[Checkin],now:i64)->Counts{let mut k=Counts::default();
    for c in cells{match c.status.as_str(){
        "needs_human"=>k.needs+=1,"failed"=>k.failed+=1,"blocked"=>k.blocked+=1,
        "working"=>{k.working+=1;if now-c.ts>900{k.stale+=1;}}
        "done"=>k.done+=1,_=>k.failed+=1}}k}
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
        "needs_human"=>(5,g[3]), "failed"=>(6,g[4]),
        _=>(6,'?'), // unknown: fail-visible
    }
}

fn draw_glyph(px:&mut [u8],w:usize,ch2:char,ox:usize,oy:usize,scale:usize,color:u8){
    let g=glyph(ch2);
    for (ry,row) in g.iter().enumerate(){for rx in 0..5{
        if row>>(4-rx)&1==1{
            for dy in 0..scale{for dx in 0..scale{
                px[(oy+ry*scale+dy)*w+(ox+rx*scale+dx)]=color;
            }}
        }
    }}
}

// One cell as CW x CH palette pixels. frame parity drives pulse/flash in full
// render; append mode passes frame=0 (steady state, cleanup re-animates).
fn cell_pixels(c:&Checkin,i:usize,now:i64,frame:usize,t:&Theme)->Vec<u8>{
    cell_pixels_n(c,i,now,frame,t,1)}
fn cell_pixels_n(c:&Checkin,i:usize,now:i64,frame:usize,t:&Theme,count:usize)->Vec<u8>{let (CW,CH)=(t.cw,t.ch);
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
    if count>1{ // collapsed summary: big count, e.g. D42
        for (j,d) in format!("{}",count).chars().enumerate(){
            if 16+j*8<CW-6{draw_glyph(&mut px,CW,d,15+j*8,4,2,ink);}}
    } else {
        for (j,d) in format!("{}",i+1).chars().enumerate(){
            draw_glyph(&mut px,CW,d,16+j*5,14,1,ink);}
    }
    // freshness ticks top-right under shape mark: 1 = >15m, 2 = >60m silent
    let ticks=if now-c.ts>3600{2}else if now-c.ts>900{1}else{0};
    for k in 0..ticks{for y in 12..15.min(CH-2){px[y*CW+CW-6-k*4]=ink;px[y*CW+CW-5-k*4]=ink;}}
    let bar=(c.note.len()/4).min(CW-6);
    for x in 0..bar{px[(CH-3)*CW+3+x]=ink;}
    px
}

fn header_state(cells:&[Checkin],now:i64,errors:usize)->(bool,bool){
    let newest=cells.iter().map(|c|c.ts).max().unwrap_or(0);
    let unknown=cells.iter().any(|c|!matches!(c.status.as_str(),
        "working"|"done"|"blocked"|"needs_human"|"failed"));
    let red=errors>0||cells.is_empty()||unknown||newest>now+300
        ||cells.iter().any(|c|matches!(c.status.as_str(),"needs_human"|"failed"))
        ||(newest>0&&now-newest>3600);
    let amber=cells.iter().any(|c|c.status=="blocked"||(c.status=="working"&&now-c.ts>900))
        ||(newest>0&&now-newest>900);
    (red,amber)}
fn header_pixels(cells:&[Checkin],width:usize,now:i64,t:&Theme)->Vec<u8>{
    header_pixels_err(cells,width,now,t,0)}
fn header_pixels_err(cells:&[Checkin],width:usize,now:i64,t:&Theme,errors:usize)->Vec<u8>{let HEADER=t.header;
    let (any_red,any_amber)=header_state(cells,now,errors);
    let head=if any_red{12}else if any_amber{13}else{14};
    let ink=text_on(head,t);
    let mut px=vec![head;width*HEADER];
    if HEADER>=8{
      // Actionable counts first, triage order: !needs Ffailed Bblocked Wworking Ddone
      // (main four always shown incl. zeros; F/S/E only when present).
      let k=counts(cells,now);
      let mut label=format!("!{}",k.needs);
      if k.failed>0{label+=&format!("F{}",k.failed);}
      label+=&format!("B{}W{}D{}",k.blocked,k.working,k.done);
      if k.stale>0{label+=&format!("S{}",k.stale);}
      if errors>0{label+=&format!("E{}",errors);}
      let scale=if HEADER>=12&&label.len()*12+38<=width{2}else{1};
      let adv=if scale==2{12}else{6};
      let mut x=3usize;
      for ch in label.chars(){if x+3*scale<width{draw_glyph(&mut px,width,ch,x,2,scale,ink);}x+=adv;}
      // freshness: render stamp HHMMZ bottom-right (UTC, labelled Z)
      let stamp=format!("{:02}{:02}Z",(now.div_euclid(3600)).rem_euclid(24),(now.div_euclid(60)).rem_euclid(60));
      let sy=if HEADER>=12{4}else{2};
      let mut x=width.saturating_sub(stamp.len()*6+2);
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
            status:field(line,"status"),note:field(line,"note"),
            ts:field(line,"ts").parse().unwrap_or(0),
            seq:field(line,"seq").parse().unwrap_or(0)};
        let valid_id=|v:&str|!v.is_empty()&&v.len()<=128
            &&v.chars().all(|ch|ch.is_ascii_alphanumeric()||"._/-".contains(ch));
        if !valid_id(&c.agent)||!valid_id(&c.lane)||c.ts<=0
            ||!matches!(c.status.as_str(),"working"|"done"|"blocked"|"needs_human"|"failed"){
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
fn append_mode(in_path:&str,gif_path:&str,agent:&str,lane:&str,now:i64,t:&Theme)->bool{let (COLS,CW,CH,GAP,HEADER)=(t.cols,t.cw,t.ch,t.gap,t.header);
    let (cells,errors)=load_cells_err(in_path);
    let disp=display_cells(&cells,now);
    if disp.iter().any(|d|d.count>1){return false;} // collapsed scale view: compaction re-sorts
    let idx=match disp.iter().position(|d|d.c.agent==agent&&d.c.lane==lane){
        Some(i)=>i, None=>return false,
    };
    let mut gif=match fs::read(gif_path){Ok(g)=>g,Err(_)=>return false};
    if gif.len()<14||&gif[0..6]!=b"GIF89a"||*gif.last().unwrap()!=0x3B{return false;}
    // Urgency order is baked into cell positions. If this check-in moved the
    // lane (or any lane), partial frames would paint the wrong cells: compact.
    let sig=order_sig(&disp);
    if !gif.windows(sig.len()).any(|w|w==sig.as_bytes()){
        eprintln!("append: triage order changed, full render (compaction)");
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
    let x0=GAP+(idx%COLS)*(CW+GAP);
    let y0=HEADER+GAP+(idx/COLS)*(CH+GAP);
    if x0+CW>width||y0+CH>height{return false;}
    let before=gif.len();
    gif.pop(); // trailer
    if HEADER>0{let head=header_pixels_err(&cells,width,now,t,errors);
    write_frame(&mut gif,0,0,width,HEADER,&head,1,30);}
    let cell=cell_pixels(&disp[idx].c,idx,now,0,t);
    write_frame(&mut gif,x0,y0,CW,CH,&cell,1,30);
    gif.push(0x3B);
    atomic_write(gif_path,&gif);
    let k=counts(&cells,now);
    println!("append cell={} ({}/{}) at {},{} frames=+2 bytes_added={} total={} triage=!{} B{} W{} D{} S{}",
        idx+1,agent,lane,x0,y0,gif.len()-before,gif.len(),k.needs,k.blocked,k.working,k.done,k.stale);
    true
}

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
        if append_mode(in_path,gif_path,agent,lane,now,&theme){return;}
        eprintln!("append: cell does not fit existing canvas, full render (compaction)");
        // fall through to full render below with shifted args
        full_render(in_path,gif_path,now,&theme);
        return;
    }
    let in_path=args.get(1).map(|s|s.as_str()).unwrap_or("checkins.jsonl");
    let out_path=args.get(2).map(|s|s.as_str()).unwrap_or("fleet.gif");
    let now=now_arg(args.get(3));
    full_render(in_path,out_path,now,&theme);
}

fn full_render(in_path:&str,out_path:&str,now:i64,t:&Theme){let (COLS,CW,CH,GAP,HEADER)=(t.cols,t.cw,t.ch,t.gap,t.header);
    let (cells,errors)=load_cells_err(in_path);
    let disp=display_cells(&cells,now);
    let n=disp.len().max(1);
    let rows=(n+COLS-1)/COLS;
    let width=COLS*CW+(COLS+1)*GAP;
    let height=HEADER+rows*CH+(rows+1)*GAP;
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
    // order signature comment: append mode compacts if triage order moved
    let sig=order_sig(&disp);
    gif.extend_from_slice(&[0x21,0xFE,sig.len() as u8]);
    gif.extend_from_slice(sig.as_bytes()); gif.push(0);
    // Frame 0 is the whole story (static thumbnail / animation off):
    // header counts + urgency-sorted cells, steady (no pulse/flash inversion),
    // held longest. Later frames only reinforce (pulse/flash).
    for frame in 0..4{
        let mut px=vec![0u8;width*height];
        let head=header_pixels_err(&cells,width,now,t,errors);
        px[..width*HEADER].copy_from_slice(&head);
        for (i,d) in disp.iter().enumerate(){
            let cell=cell_pixels_n(&d.c,i,now,frame,t,d.count);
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
    println!("cells={} display={} {}x{} frames=4 bytes={} red={} amber={} errors={} as_of={} triage=!{} F{} B{} W{} D{} S{}",
        cells.len(),disp.len(),width,height,gif.len(),any_red,any_amber,errors,now,
        k.needs,k.failed,k.blocked,k.working,k.done,k.stale);
    for d in &disp{println!("{}/{} {} age={}s x{} {}",d.c.agent,d.c.lane,d.c.status,now-d.c.ts,d.count,d.c.note);}
}
