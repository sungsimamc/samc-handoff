// VetSync 입원 대시보드 수집 스크립트 — collector.py가 page.evaluate로 주입한다.
// 선택자는 scripts\vetsync_extract.js(2026-11-30 검증)와 같고, 2026-12-03 실제 화면에서 다시 확인함.
//   차트 격자: div.no-scrollbar.border.border-grey-50 안의 div.grid, 자식 25개 = 항목명 + 0~23시 칸
//   완료 칸 = 하위 .bg-main-70 / 예정 칸 = 하위 .chart-cell-marked / 칸 글자 = 값 + 기록자 이름
//   textarea[0] = 주의사항, [1] = 인계사항
(() => {
  const vd = window.__vd = {};
  vd.sleep = ms => new Promise(r => setTimeout(r, ms));
  vd.kstToday = () => { const d = new Date(Date.now() + 9 * 3600e3); return `${d.getUTCFullYear()}년 ${d.getUTCMonth() + 1}월 ${d.getUTCDate()}일`; };
  vd.target = vd.kstToday();
  vd.curDate = () => ([...document.querySelectorAll('button')].map(b => b.getAttribute('aria-label') || '').find(a => /^날짜 선택/.test(a)) || '').replace('날짜 선택, 현재 ', '');
  vd.isLogin = () => !!document.querySelector('input[type=password]');
  vd.onChart = () => !!document.querySelector('div.no-scrollbar.border.border-grey-50');

  // 대시보드(차트 목록)에서 입원 명단. '더 불러오기'가 없어질 때까지 누른다.
  vd.roster = async () => {
    for (let k = 0; k < 10; k++) {
      const more = [...document.querySelectorAll('button')].find(b => b.innerText.trim() === '더 불러오기');
      if (!more) break; more.click(); await vd.sleep(1500);
    }
    const L = (document.querySelector('main')?.innerText || '').split('\n').map(s => s.trim()).filter(Boolean);
    const out = [];
    for (let i = 0; i < L.length; i++) {
      if (!/^#\d{9}$/.test(L[i])) continue;
      const j = L.indexOf('CC:', i), dx = L.indexOf('DX:', i);
      out.push({ animalNo: L[i].slice(1), name: L[i + 1], status: L[i - 1], ward: L[i - 2], discharged: L[i - 1] === '퇴원',
        cc: (j > 0 && j < i + 16) ? L[j + 1] : '', dx: (dx > 0 && dx < i + 18) ? L[dx + 1] : '' });
    }
    return out;
  };

  // 대시보드 카드(동물번호)를 눌러 차트 화면으로 들어간다.
  vd.openChart = async (animalNo) => {
    const el = [...document.querySelectorAll('main *')].find(e => e.childElementCount === 0 && e.textContent.trim() === '#' + animalNo);
    if (!el) return 'card not found';
    let c = el;
    for (let k = 0; k < 8 && c; k++) { if (c.getAttribute && (c.getAttribute('role') === 'button' || c.tagName === 'A')) break; c = c.parentElement; }
    (c || el).click();
    for (let k = 0; k < 20; k++) { await vd.sleep(500); if (vd.onChart()) return 'ok'; }
    return 'chart not shown';
  };

  vd.goToday = async () => {
    for (let k = 0; k < 4; k++) {
      if (vd.curDate() === vd.target) return true;
      const t = [...document.querySelectorAll('.w-\\[220px\\] *')].find(e => e.childElementCount === 0 && e.textContent.trim() === '오늘');
      if (t) { t.click(); await vd.sleep(2500); } else { await vd.sleep(1000); }
    }
    return vd.curDate() === vd.target;
  };

  const clean = s => (s || '').replace(/\s*\n\s*/g, ' ').trim();
  vd.read = () => {
    const box = document.querySelector('div.no-scrollbar.border.border-grey-50');
    const grids = box ? [...box.querySelectorAll('div.grid')].filter(g => g.children.length === 25).slice(1) : [];
    const rows = grids.map(r => {
      const label = clean(r.children[0].innerText);
      const cells = [];
      [...r.children].slice(1).forEach((c, h) => {
        const t = clean(c.innerText).slice(0, 40), d = !!c.querySelector('.bg-main-70'), m = !!c.querySelector('.chart-cell-marked');
        if (t || d || m) cells.push([h, (d ? 'D' : '') + (m ? 'M' : ''), t]);
      });
      return { label, cells };
    }).filter(r => r.label && !/^항목명 입력/.test(r.label));
    const m = document.querySelector('main')?.innerText || '';
    const i = Math.max(m.lastIndexOf('개 / '), m.lastIndexOf('고양이 / '));
    const hdr = i >= 0 ? m.slice(Math.max(0, i - 40), m.indexOf('자동 연장', i) > 0 ? m.indexOf('자동 연장', i) : i + 160).replace(/\n/g, ' ') : '';
    const notes = [...document.querySelectorAll('textarea')].map(t => t.value || '');
    return { hdr, caution: (notes[0] || '').slice(0, 600), handoff: (notes[1] || '').slice(0, 600), rows, date: vd.curDate() };
  };

  // 왼쪽 환자 목록에서 이름으로 선택한 뒤 오늘 차트를 읽는다.
  vd.collect = async (name) => {
    if (!await vd.goToday()) return { error: 'cannot reach today: ' + vd.curDate() };
    const items = [...document.querySelectorAll('div[role=button]')].filter(d => d.closest('.w-\\[220px\\]'));
    const it = items.find(d => { const n = d.querySelector('span'); return n && n.textContent.trim() === name; });
    if (!it) return { error: 'not in chart list' };
    it.click(); await vd.sleep(2500);
    if (vd.curDate() !== vd.target) return { error: 'date mismatch ' + vd.curDate() };
    return vd.read();
  };
  // 전날 차트 (배뇨 12시간·배변 24시간 확인용).
  // 2026-12-03 확인: '이전 날짜'를 누르면 날짜 글자와 왼쪽 목록만 바뀌고 격자는 그대로다.
  // 목록에서 환자를 다시 눌러야 그날 차트(주소가 바뀜)가 열린다.
  vd.toPrevDay = async () => {
    const before = vd.curDate();
    const prev = [...document.querySelectorAll('button')].find(b => b.getAttribute('aria-label') === '이전 날짜');
    if (!prev) return { error: 'no prev button' };
    prev.click();
    for (let k = 0; k < 30 && vd.curDate() === before; k++) await vd.sleep(300);
    await vd.sleep(1500);
    return vd.curDate() === before ? { error: 'date did not change' } : { date: vd.curDate() };
  };
  vd.collectHere = async (name) => {
    const items = [...document.querySelectorAll('div[role=button]')].filter(d => d.closest('.w-\\[220px\\]'));
    const it = items.find(d => { const n = d.querySelector('span'); return n && n.textContent.trim() === name; });
    if (!it) return { absent: true };
    const url = location.href;
    it.click();
    let moved = false;
    for (let k = 0; k < 32; k++) { await vd.sleep(250); if (location.href !== url && vd.onChart()) { moved = true; break; } }
    await vd.sleep(1200);
    if (!moved) return { error: 'chart did not change' };
    return vd.read();
  };
  return 'vd ready ' + vd.target;
})();
