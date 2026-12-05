import { useEffect, useState } from 'react';

declare global { interface Window { Telegram?: { WebApp?: { ready: () => void; expand: () => void; initData: string; initDataUnsafe?: { user?: { id: number; first_name: string; username?: string; photo_url?: string } } } } } }
const API = import.meta.env.VITE_API_URL || 'http://localhost:8000';
const WS = API.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
type Room = { id: string; title: string; mode: string; players: number; max_players: number; status: string };
export default function App() {
  const [rooms,setRooms] = useState<Room[]>([]);
  const [name,setName] = useState('Игрок');
  const [points,setPoints] = useState(1000);
  const [loading,setLoading] = useState(true);
  const [error,setError] = useState('');
  useEffect(() => {
    const tg = window.Telegram?.WebApp; tg?.ready(); tg?.expand();
    const user = tg?.initDataUnsafe?.user; if (user?.first_name) setName(user.first_name);
    let socket: WebSocket | null = null;
    let reconnectTimer: number | undefined;
    let stopped = false;
    fetch(API + '/api/rooms').then(r => { if (!r.ok) throw new Error('Не удалось загрузить комнаты'); return r.json(); })
      .then(data => setRooms(data.rooms || [])).catch(() => setError('Сервер пока не подключён. Проверьте адрес API.')).finally(() => setLoading(false));
    const connect = () => {
      if (stopped) return;
      socket = new WebSocket(WS + '/ws/rooms');
      socket.onmessage = event => {
        try { const data = JSON.parse(event.data); setRooms(data.rooms || []); } catch { /* ignore malformed update */ }
      };
      socket.onclose = () => { if (!stopped) reconnectTimer = window.setTimeout(connect, 2500); };
      socket.onerror = () => socket?.close();
    };
    connect();
    return () => { stopped = true; if (reconnectTimer) window.clearTimeout(reconnectTimer); socket?.close(); };
  }, []);
  async function createRoom(mode: string) {
    setError('');
    try {
      const r = await fetch(API + '/api/rooms', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title: mode === 'custom' ? 'Своя комната' : 'Быстрая игра', mode, max_players:2}) });
      if (!r.ok) throw new Error('Не удалось создать комнату');
      const data = await r.json(); setRooms(old => [data.room, ...old.filter(room => room.id !== data.room.id)]);
    } catch { setError('Не удалось создать комнату. Проверьте подключение сервера.'); }
  }
  return <main className="shell">
    <header className="top"><div className="brand"><span className="mark">A</span><div><b>ALASKA <i>21</i></b><small>MULTIPLAYER CARD CLUB</small></div></div><div className="balance"><small>ДЕМО-БАЛАНС</small><strong>✦ {points.toLocaleString('ru-RU')}</strong></div></header>
    <section className="welcome"><div className="eyebrow">WELCOME BACK</div><h1>Привет, {name}</h1><p>Твоя следующая партия начинается здесь.</p></section>
    <section className="hero"><div className="hero-copy"><span className="pill">36 КАРТ · 2 ИГРОКА</span><h2>Проверь свою<br/><em>интуицию.</em></h2><p>Набери 21 очко. Не больше.</p><button className="primary" onClick={()=>createRoom('classic')}>Найти игру <span>↗</span></button></div><div className="cards" aria-hidden="true"><div className="playing-card card-back">A<span>♠</span></div><div className="playing-card card-front">K<span>♥</span></div></div></section>
    <section className="section-head"><div><div className="eyebrow">LIVE TABLES</div><h2>Игровые комнаты</h2></div><span className="live"><i/> LIVE</span></section>
    <div className="room-grid">{['10 очков','20 очков','30 очков'].map((v,i)=><button className="room-tile" key={v} onClick={()=>createRoom(['10','20','30'][i])}><span className="room-icon">♠</span><b>{v}</b><small>Быстрая комната</small><span className="plus">＋</span></button>)}</div>
    <button className="custom" onClick={()=>createRoom('custom')}><span>＋</span><div><b>Создать свою комнату</b><small>Настрой собственную игровую сессию</small></div><strong>→</strong></button>
    <section className="section-head"><div><div className="eyebrow">OPEN NOW</div><h2>Открытые столы</h2></div><span className="count">{rooms.length} комнат</span></section>
    {loading ? <div className="empty">Загружаем комнаты…</div> : rooms.length ? rooms.map(room=><div className="room-row" key={room.id}><div className="room-avatar">♣</div><div className="room-info"><b>{room.title}</b><small>{room.players}/{room.max_players} игроков · {room.status}</small></div><button className="join" onClick={()=>setError('Игровой стол подключим следующим этапом.')}>Войти</button></div>) : <div className="empty">Пока нет открытых комнат. Создай первую!</div>}
    {error && <div className="error">{error}</div>}
    <footer>ALASKA 21 <span>ИГРАЙ ОТВЕТСТВЕННО · ДЕМО-ОЧКИ</span></footer>
  </main>;
}
