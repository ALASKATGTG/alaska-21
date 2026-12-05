import { useEffect, useState } from 'react';

declare global { interface Window { Telegram?: { WebApp?: { ready: () => void; expand: () => void; initData: string; initDataUnsafe?: { user?: { id: number; first_name: string; username?: string; photo_url?: string } } } } } }
const API = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '');
const WS = API.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
type Room = { id: string; title: string; mode: string; players: number; max_players: number; status: string };
export default function App() {
  const [rooms,setRooms] = useState<Room[]>([]);
  const [name,setName] = useState('Игрок');
  const [points] = useState(1000);
  const [loading,setLoading] = useState(true);
  const [creating,setCreating] = useState(false);
  const [error,setError] = useState('');
  useEffect(() => {
    const tg = window.Telegram?.WebApp; tg?.ready(); tg?.expand();
    const user = tg?.initDataUnsafe?.user; if (user?.first_name) setName(user.first_name);
    let socket: WebSocket | null = null;
    let reconnectTimer: number | undefined;
    let stopped = false;
    fetch(API + '/api/rooms').then(r => { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
      .then(data => setRooms(data.rooms || [])).catch(e => setError('Не удалось загрузить комнаты: ' + (e?.message || 'ошибка сети')))
      .finally(() => setLoading(false));
    const connect = () => {
      if (stopped) return;
      try {
        socket = new WebSocket(WS + '/ws/rooms');
        socket.onmessage = event => {
          try { const data = JSON.parse(event.data); setRooms(data.rooms || []); } catch { /* ignore */ }
        };
        socket.onclose = () => { if (!stopped) reconnectTimer = window.setTimeout(connect, 2500); };
        socket.onerror = () => socket?.close();
      } catch { /* HTTP API remains available without live updates */ }
    };
    connect();
    return () => { stopped = true; if (reconnectTimer) window.clearTimeout(reconnectTimer); socket?.close(); };
  }, []);
  async function createRoom(mode: string) {
    if (creating) return;
    setError('');
    setCreating(true);
    try {
      const r = await fetch(API + '/api/rooms', { method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify({title: mode === 'custom' ? 'Своя комната' : 'Быстрая игра', mode, max_players:2}) });
      if (!r.ok) {
        const detail = await r.text();
        throw new Error('HTTP ' + r.status + (detail ? ': ' + detail.slice(0, 180) : ''));
      }
      const data = await r.json();
      if (!data.room) throw new Error('Сервер не вернул созданную комнату');
      setRooms(old => [data.room, ...old.filter(room => room.id !== data.room.id)]);
      setError('Комната создана. Ожидает второго игрока.');
    } catch (e: any) {
      setError('Не удалось создать комнату. ' + (e?.message || 'Проверь адрес API и деплой Backend.'));
    } finally {
      setCreating(false);
    }
  }
  return <main className="shell">
    <header className="top"><div className="brand"><span className="mark">A</span><div><b>ALASKA <i>21</i></b><small>MULTIPLAYER CARD CLUB</small></div></div><div className="balance"><small>ДЕМО-БАЛАНС</small><strong>✦ {points.toLocaleString('ru-RU')}</strong></div></header>
    <section className="welcome"><div className="eyebrow">WELCOME BACK</div><h1>Привет, {name}</h1><p>Твоя следующая партия начинается здесь.</p></section>
    <section className="hero"><div className="hero-copy"><span className="pill">36 КАРТ · 2 ИГРОКА</span><h2>Проверь свою<br/><em>интуицию.</em></h2><p>Набери 21 очко. Не больше.</p><button type="button" className="primary" disabled={creating} onClick={() => createRoom('classic')}>{creating ? 'Создаём…' : 'Найти игру'} <span>↗</span></button></div><div className="cards" aria-hidden="true"><div className="playing-card card-back">A<span>♠</span></div><div className="playing-card card-front">K<span>♥</span></div></div></section>
    <section className="section-head"><div><div className="eyebrow">LIVE TABLES</div><h2>Игровые комнаты</h2></div><span className="live"><i/> LIVE</span></section>
    <div className="room-grid">{['10 очков','20 очков','30 очков'].map((v,i)=><button type="button" className="room-tile" key={v} disabled={creating} onClick={() => createRoom(['10','20','30'][i])}><span className="room-icon">♠</span><b>{v}</b><small>Быстрая комната</small><span className="plus">＋</span></button>)}</div>
    <button type="button" className="custom" disabled={creating} onClick={() => createRoom('custom')}><span>＋</span><div><b>{creating ? 'Создаём комнату…' : 'Создать свою комнату'}</b><small>Настрой собственную игровую сессию</small></div><strong>→</strong></button>
    <section className="section-head"><div><div className="eyebrow">OPEN NOW</div><h2>Открытые столы</h2></div><span className="count">{rooms.length} комнат</span></section>
    {loading ? <div className="empty">Загружаем комнаты…</div> : rooms.length ? rooms.map(room=><div className="room-row" key={room.id}><div className="room-avatar">♣</div><div className="room-info"><b>{room.title}</b><small>{room.players}/{room.max_players} игроков · {room.status}</small></div><button type="button" className="join" onClick={()=>setError('Вход в игровой стол появится после реализации самой игровой партии.')}>Войти</button></div>) : <div className="empty">Пока нет открытых комнат. Создай первую!</div>}
    {error && <div className="error" role="status">{error}</div>}
    <footer>ALASKA 21 <span>ИГРАЙ ОТВЕТСТВЕННО · ДЕМО-ОЧКИ</span></footer>
  </main>;
}
