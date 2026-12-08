/// Validate the geometry accepted by grim/slurp, including negative monitor coordinates.
pub fn parse(s: &str) -> Option<()> {
    let (xy, wh) = s.trim().split_once(' ')?;
    let (x, y) = xy.split_once(',')?;
    let (w, h) = wh.split_once('x')?;
    let x: i32 = x.parse().ok()?;
    let y: i32 = y.parse().ok()?;
    let w: i32 = w.parse().ok()?;
    let h: i32 = h.parse().ok()?;
    x.checked_add(w)?;
    y.checked_add(h)?;
    (w > 0 && h > 0 && w <= 32768 && h <= 32768).then_some(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn rejects_bad_regions() {
        for s in [
            "",
            "0,0 0x5",
            "0,0 -1x5",
            "foo",
            "1,2 999999x2",
            "2147483647,0 10x10",
        ] {
            assert!(parse(s).is_none());
        }
        assert!(parse("-100,20 300x200\n").is_some());
    }
}
