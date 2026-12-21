//! GIF89a roundtrip: header, NETSCAPE loop, LZW decode parity, trailer.
use fleet_gif_core::gif::{decode, try_encode_animation};
#[test]
fn gif89a_roundtrip_multiframe() {
    let a=vec![1u8;64]; let mut b=a.clone(); b[9]=5; b[10]=5;
    let gif=try_encode_animation(&[a.clone(),b.clone()],8,8,&[50,50]).unwrap();
    assert_eq!(&gif[0..6],b"GIF89a");
    assert!(gif.windows(11).any(|w|w==b"NETSCAPE2.0"));
    assert_eq!(*gif.last().unwrap(),0x3b);
    let d=decode(&gif).unwrap(); assert_eq!(d.frames.len(),2);
    assert_eq!(d.frames[0].canvas,a); assert_eq!(d.frames[1].canvas,b);
    assert!(decode(&gif[..gif.len()-3]).is_err());
}
#[test]
fn gif_rejects_bad_geometry() {
    assert!(try_encode_animation(&[vec![1u8;3]],8,8,&[50]).is_err());
    assert!(try_encode_animation(&[],8,8,&[]).is_err());
}
