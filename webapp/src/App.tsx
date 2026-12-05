import { useEffect, useState } from 'react';

declare global {
  interface Window {
    Telegram?: {
      WebApp?: {
        ready: () => void;
        expand: () => void;
        initData: string;
        initDataUnsafe?: { user?: { id: number; first_name: string; username?: string } };
      };
    };
  }
}
const API = (import.meta.env.VITE_API_URL || 'http://localhost:8000').replace(/\/$/, '');
const WS = API.replace(/^https:/, 'wss:').replace(/^http:/, 'ws:');
type Room = { id: string; title: string; mode: string; players: number; max_players: number; status: string };
type GamePlayer = { player_id: string; name: string; cards: string[]; card_count: number; score: number | null; stood: boolean; is_you: boolean };
type Game = { status: string; players: GamePlayer[]; current_turn: string | null; your_turn: boolean; winner: string | null; message: string; rematch_ready?: string[]; round?: number };
function getPlayerId() {
  // Keep IDs already issued by older versions so existing rooms and demo balances
  // remain attached to the same player after the Telegram SDK is enabled.
  let id = localStorage.getItem('alaska21_player_id');
  if (id) return id;

  const telegramId = window.Telegram?.WebApp?.initDataUnsafe?.user?.id;
  id = telegramId
    ? 'tg_' + telegramId
    : (window.crypto?.randomUUID?.() || ('p_' + Math.random().toString(36).slice(2) + Date.now().toString(36)));
  localStorage.setItem('alaska21_player_id', id);
  return id;
}
export default function App() {
  const [rooms, setRooms] = useState<Room[]>([]);
  const [name, setName] = useState('Игрок');
  const [points, setPoints] = useState(1000);
  const [adminStats, setAdminStats] = useState<{demo_points:number; wins:number; players:number} | null>(null);
  const [adjustPlayerId, setAdjustPlayerId] = useState('');
  const [adjustAmount, setAdjustAmount] = useState('100');
  const [loading, setLoading] = useState(true);
  const [creating, setCreating] = useState(false);
  const [roomCode, setRoomCode] = useState('');
  const [joiningByCode, setJoiningByCode] = useState(false);
  const [error, setError] = useState('');
  const [activeRoom, setActiveRoom] = useState<Room | null>(null);
  const [game, setGame] = useState<Game | null>(null);
  const [waiting, setWaiting] = useState(false);
  const [adminOpen, setAdminOpen] = useState(false);
  const [adminPassword, setAdminPassword] = useState('');
  const [adminReady, setAdminReady] = useState(false);
  const [adminRooms, setAdminRooms] = useState<Room[]>([]);
  const [adminBusy, setAdminBusy] = useState(false);
  const playerId = getPlayerId();

  async function request(path: string, options?: RequestInit) {
    const response = await fetch(API + path, options);
    if (!response.ok) {
      const raw = await response.text();
      let detail = raw;
      try {
        const parsed = JSON.parse(raw);
        detail = parsed.detail || parsed.message || raw;
      } catch { /* response is plain text */ }
      throw new Error('HTTP ' + response.status + (detail ? ': ' + String(detail).slice(0, 220) : ''));
    }
    return response.json();
  }

  useEffect(() => {
    const tg = window.Telegram?.WebApp;
    tg?.ready();
    tg?.expand();
    const user = tg?.initDataUnsafe?.user;
    if (user?.first_name) setName(user.first_name);
    const refreshProfile = () => {
      request('/api/profile?player_id=' + encodeURIComponent(getPlayerId()))
        .then(data => setPoints(data.balance ?? 1000))
        .catch(() => {});
    };
    refreshProfile();
    // Обновляем баланс и в лобби, даже если игрок не находится за игровым столом.
    const profileTimer = window.setInterval(refreshProfile, 2500);
    let socket: WebSocket | null = null;
    let reconnectTimer: number | undefined;
    let stopped = false;
    const refreshRooms = () => request('/api/rooms')
      .then(data => setRooms(data.rooms || []))
      .catch(e => setError('Не удалось загрузить комнаты: ' + e.message))
      .finally(() => setLoading(false));
    refreshRooms();
    // HTTP refresh is a fallback for Telegram clients or networks that block WebSockets.
    const roomsTimer = window.setInterval(refreshRooms, 4000);
    const connect = () => {
      if (stopped) return;
      try {
        socket = new WebSocket(WS + '/ws/rooms');
        socket.onmessage = event => {
          try { const data = JSON.parse(event.data); setRooms(data.rooms || []); } catch { /* ignore */ }
        };
        socket.onclose = () => { if (!stopped) reconnectTimer = window.setTimeout(connect, 2500); };
        socket.onerror = () => socket?.close();
      } catch { /* HTTP fallback */ }
    };
    connect();
    return () => { stopped = true; window.clearInterval(profileTimer); window.clearInterval(roomsTimer); if (reconnectTimer) window.clearTimeout(reconnectTimer); socket?.close(); };
  }, []);

  useEffect(() => {
    if (!activeRoom) return;
    let stopped = false;
    const refresh = async () => {
      try {
        const data = await request('/api/rooms/' + activeRoom.id + '/game?player_id=' + encodeURIComponent(playerId));
        if (stopped) return;
        setWaiting(Boolean(data.waiting || !data.game));
        if (data.game) setGame(data.game);
        request('/api/profile?player_id=' + encodeURIComponent(playerId)).then(profile => setPoints(profile.balance ?? 1000)).catch(() => {});
      } catch (e: any) {
        if (!stopped) setError('Не удалось обновить партию: ' + e.message);
      }
    };
    refresh();
    const timer = window.setInterval(refresh, 1800);
    return () => { stopped = true; window.clearInterval(timer); };
  }, [activeRoom?.id, playerId]);

  async function createRoom(mode: string) {
    if (creating) return;
    setCreating(true);
    setError('');
    try {
      const data = await request('/api/rooms', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          title: mode === 'custom' ? 'Своя комната' : 'Быстрая игра',
          mode, max_players: 2, player_id: playerId, player_name: name
        })
      });
      setRooms(old => [data.room, ...old.filter(room => room.id !== data.room.id)]);
      setGame(null);
      setWaiting(true);
      setActiveRoom(data.room);
    } catch (e: any) {
      setError('Не удалось создать комнату. ' + e.message);
    } finally {
      setCreating(false);
    }
  }

  async function joinRoom(room: Room) {
    setError('');
    try {
      const data = await request('/api/rooms/' + room.id + '/join', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ player_id: playerId, player_name: name })
      });
      setActiveRoom(data.room);
      setGame(data.game || null);
      setWaiting(!data.game);
    } catch (e: any) {
      setError('Не удалось войти: ' + e.message);
    }
  }

  async function joinByCode() {
    const code = roomCode.trim().toUpperCase();
    if (!code || joiningByCode) return;
    setJoiningByCode(true);
    setError('');
    try {
      const data = await request('/api/rooms/' + encodeURIComponent(code) + '/join', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ player_id: playerId, player_name: name })
      });
      setRoomCode('');
      setRooms(old => [data.room, ...old.filter(room => room.id !== data.room.id)]);
      setActiveRoom(data.room);
      setGame(data.game || null);
      setWaiting(!data.game);
    } catch (e: any) {
      setError('Не удалось подключиться по коду. Проверь код комнаты: ' + e.message);
    } finally {
      setJoiningByCode(false);
    }
  }

  async function requestRematch() {
    if (!activeRoom) return;
    setError('');
    try {
      const data = await request('/api/rooms/' + activeRoom.id + '/rematch', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ player_id: playerId })
      });
      setGame(data.game);
    } catch (e: any) {
      setError('Не удалось начать новый раунд: ' + e.message);
    }
  }

  async function act(action: 'hit' | 'stand') {
    if (!activeRoom || !game?.your_turn) return;
    setError('');
    try {
      const data = await request('/api/rooms/' + activeRoom.id + '/action', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ player_id: playerId, action })
      });
      setGame(data.game);
    } catch (e: any) {
      setError('Не удалось выполнить ход: ' + e.message);
    }
  }


  async function loadAdminRooms(password = adminPassword) {
    setAdminBusy(true);
    setError('');
    try {
      const data = await request('/api/admin/rooms', { headers: { 'X-Admin-Password': password } });
      setAdminRooms(data.rooms || []);
      const stats = await request('/api/admin/stats', { headers: { 'X-Admin-Password': password } });
      setAdminStats(stats);
      setAdminReady(true);
    } catch (e: any) {
      setAdminReady(false);
      setError('Не удалось открыть админ-панель: ' + e.message);
    } finally { setAdminBusy(false); }
  }

  async function adjustBalanceAdmin() {
    if (!adjustPlayerId.trim() || !adjustAmount.trim()) return;
    setAdminBusy(true);
    setError('');
    try {
      const result = await request('/api/admin/balance', {
        method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Admin-Password': adminPassword },
        body: JSON.stringify({ player_id: adjustPlayerId.trim(), amount: Number(adjustAmount) })
      });
      setError('Баланс обновлён. ID: ' + result.player_id + ' · Новый баланс: ' + Number(result.balance).toLocaleString('ru-RU') + ' демо-очков.');
      if (result.player_id === playerId) setPoints(result.balance);
      const stats = await request('/api/admin/stats', { headers: { 'X-Admin-Password': adminPassword } });
      setAdminStats(stats);
    } catch (e: any) {
      setError('Не удалось изменить баланс: ' + e.message);
    } finally { setAdminBusy(false); }
  }

  async function deleteRoomAdmin(room: Room) {
    if (!window.confirm('Удалить комнату ' + room.id + '? Это действие нельзя отменить.')) return;
    setAdminBusy(true);
    setError('');
    try {
      await request('/api/admin/rooms/' + room.id, {
        method: 'DELETE', headers: { 'X-Admin-Password': adminPassword }
      });
      setAdminRooms(old => old.filter(item => item.id !== room.id));
      setRooms(old => old.filter(item => item.id !== room.id));
      if (activeRoom?.id === room.id) leaveTable();
    } catch (e: any) {
      setError('Не удалось удалить комнату: ' + e.message);
    } finally { setAdminBusy(false); }
  }

  async function leaveTable() {
    const room = activeRoom;
    if (room) {
      try {
        await request('/api/rooms/' + room.id + '/leave', {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ player_id: playerId })
        });
      } catch { /* the room may already have been deleted by an administrator */ }
    }
    setActiveRoom(null);
    setGame(null);
    setWaiting(false);
    setError('');
    request('/api/rooms').then(data => setRooms(data.rooms || [])).catch(() => {});
  }

  if (activeRoom) {
    const me = game?.players.find(p => p.is_you);
    const opponent = game?.players.find(p => !p.is_you);
    return <main className="shell">
      <header className="top"><div className="brand"><span className="mark">A</span><div><b>ALASKA <i>21</i></b><small>MULTIPLAYER CARD CLUB</small></div></div><div className="balance"><small>БЕСПЛАТНАЯ ИГРА</small><strong>✦ ДЕМО</strong></div></header>
      <button className="back-button" onClick={leaveTable}>← Выйти к комнатам</button>
      <section className="table-panel">
        <div className="eyebrow">ИГРОВОЙ СТОЛ · {activeRoom.id} · РАУНД {game?.round ?? 1}</div>
        <h1>{activeRoom.title}</h1>
        {waiting || !game ? <div className="waiting-panel"><div className="waiting-spinner">♠</div><h2>Ожидаем второго игрока</h2><p>Отправь другу ссылку на мини-приложение. Когда он войдёт в эту комнату, партия начнётся автоматически.</p><div className="room-code">КОД КОМНАТЫ <b>{activeRoom.id}</b></div><button type="button" className="copy-room-code" onClick={async () => { try { await navigator.clipboard.writeText(activeRoom.id); setError('Код комнаты скопирован. Отправь его другу.'); } catch { window.prompt('Скопируй код комнаты:', activeRoom.id); } }}>Скопировать код</button><p className="room-share-hint">Другу нужно открыть ALASKA 21, вставить этот код в поле «Войти по коду комнаты» и нажать «Подключиться».</p></div> : <>
          <div className="game-status">{game.status === 'playing' ? (game.your_turn ? 'ВАШ ХОД' : 'ХОД СОПЕРНИКА') : 'ПАРТИЯ ЗАВЕРШЕНА'}</div>
          <div className="player-panel"><div className="player-heading"><b>{opponent?.name || 'Соперник'}</b><span>{opponent?.stood ? 'Остановился' : 'В игре'}</span></div><div className="cards-hand">{Array.from({ length: opponent?.card_count || 0 }).map((_, i) => <div className="playing-card hidden-card" key={i}>A<span>♠</span></div>)}</div><small>Карт: {opponent?.card_count || 0}</small></div>
          <div className="table-divider"><span>ALASKA 21</span></div>
          <div className="player-panel you-panel"><div className="player-heading"><b>{me?.name || 'Вы'} · Вы</b><strong>{me?.score ?? 0} очков</strong></div><div className="cards-hand">{(me?.cards || []).map((card, i) => <div className={'playing-card face-card ' + (card.includes('♥') || card.includes('♦') ? 'red-card' : '')} key={i}>{card.slice(0, -1)}<span>{card.slice(-1)}</span></div>)}</div><small>{me?.stood ? 'Вы завершили ход' : 'Ваши карты'}</small></div>
          {game.message && <div className="game-message">{game.message}</div>}
          {game.status === 'playing' ? <div className="game-actions"><button className="primary" disabled={!game.your_turn || me?.stood} onClick={() => act('hit')}>Взять карту</button><button className="secondary-action" disabled={!game.your_turn || me?.stood} onClick={() => act('stand')}>Хватит</button></div> : <div className="rematch-panel">
            <p>{game.rematch_ready?.includes(playerId) ? 'Вы готовы. Ожидаем подтверждение соперника…' : 'Хотите сыграть ещё один бесплатный раунд?'}</p>
            <button className="primary replay-button" disabled={game.rematch_ready?.includes(playerId)} onClick={requestRematch}>{game.rematch_ready?.includes(playerId) ? 'Ожидаем соперника…' : 'Сыграть ещё раз'}</button>
          </div>}
          <p className="rules-note">Цель — набрать 21 очко или максимально близкое значение, не превышая 21.</p>
        </>}
      </section>
      {error && <div className="error">{error}</div>}
      <footer>ALASKA 21 <span>ТОЛЬКО БЕСПЛАТНЫЕ ДЕМО-ОЧКИ</span></footer>
    </main>;
  }

  return <main className="shell">
    <header className="top"><div className="brand"><span className="mark">A</span><div><b>ALASKA <i>21</i></b><small>MULTIPLAYER CARD CLUB</small></div></div><div className="balance"><small>ДЕМО-БАЛАНС</small><strong>✦ {points.toLocaleString('ru-RU')}</strong></div></header>

    <div className="admin-entry"><button className="admin-toggle" onClick={() => setAdminOpen(v => !v)}>⚙ Панель администратора</button></div>
    {adminOpen && <section className="admin-panel">
      <div className="eyebrow">ADMINISTRATION</div><h2>Управление ALASKA 21</h2>
      {adminReady && <div className="admin-stats">
        <b>Демо-статистика администратора</b>
        <span>Демо-показатель 10% за победы: ✦ {adminStats?.demo_points ?? 0}</span>
        <span>Побед: {adminStats?.wins ?? 0} · Игроков: {adminStats?.players ?? 0}</span>
        <small>Это только статистический показатель, не переводится с балансов игроков и не имеет денежной стоимости.</small>
      </div>}
      {!adminReady ? <div className="admin-login">
        <input type="password" value={adminPassword} onChange={e => setAdminPassword(e.target.value)} placeholder="Пароль администратора" />
        <button className="primary" disabled={!adminPassword || adminBusy} onClick={() => loadAdminRooms()}>Войти</button>
      </div> : <>
        <div className="admin-toolbar"><span>{adminRooms.length} комнат в базе</span><button className="admin-refresh" disabled={adminBusy} onClick={() => loadAdminRooms()}>Обновить</button></div>
        <div className="admin-balance-tools">
          <b>Изменить демо-баланс игрока</b>
          <input value={adjustPlayerId} onChange={e => setAdjustPlayerId(e.target.value)} placeholder="ID игрока" />
          <input type="number" value={adjustAmount} onChange={e => setAdjustAmount(e.target.value)} placeholder="Изменение (+/-)" />
          <button className="primary" disabled={adminBusy || !adjustPlayerId.trim() || !adjustAmount.trim()} onClick={adjustBalanceAdmin}>Применить</button>
        </div>
        {adminRooms.length ? adminRooms.map(room => <div className="admin-room" key={room.id}>
          <div><b>{room.title}</b><small>#{room.id} · {room.players}/{room.max_players} · {room.status}</small></div>
          <button className="delete-room" disabled={adminBusy} onClick={() => deleteRoomAdmin(room)}>Удалить</button>
        </div>) : <div className="empty">Комнат пока нет.</div>}
        <button className="admin-logout" onClick={() => { setAdminReady(false); setAdminPassword(''); setAdminRooms([]); setAdminStats(null); }}>Выйти из админ-панели</button>
      </>}
    </section>}
    <section className="welcome"><div className="eyebrow">WELCOME BACK</div><h1>Привет, {name}</h1><p>Твоя следующая партия начинается здесь.</p><small className="player-id">ID игрока: {playerId}</small></section>
    <section className="hero"><div className="hero-copy"><span className="pill">36 КАРТ · 2 ИГРОКА</span><h2>Проверь свою<br/><em>интуицию.</em></h2><p>Набери 21 очко. Не больше.</p><button type="button" className="primary" disabled={creating} onClick={() => createRoom('classic')}>{creating ? 'Создаём…' : 'Создать игру'} <span>↗</span></button></div><div className="cards" aria-hidden="true"><div className="playing-card card-back">A<span>♠</span></div><div className="playing-card card-front">K<span>♥</span></div></div></section>
    <section className="section-head"><div><div className="eyebrow">LIVE TABLES</div><h2>Быстрые комнаты</h2></div><span className="live"><i/> LIVE</span></section>
    <div className="room-grid">{['10 очков','20 очков','30 очков'].map((v,i)=><button type="button" className="room-tile" key={v} disabled={creating} onClick={() => createRoom(['10','20','30'][i])}><span className="room-icon">♠</span><b>{v}</b><small>Бесплатная игра</small><span className="plus">＋</span></button>)}</div>
    <button className="custom" disabled={creating} onClick={() => createRoom('custom')}><span>＋</span><div><b>{creating ? 'Создаём комнату…' : 'Создать свою комнату'}</b><small>Пригласи второго игрока за стол</small></div><strong>→</strong></button>
    <section className="join-code-panel">
      <div className="eyebrow">PRIVATE TABLE</div>
      <h2>Войти по коду комнаты</h2>
      <p>Попроси у создателя комнаты код и введи его здесь.</p>
      <div className="join-code-controls">
        <input aria-label="Код комнаты" value={roomCode} onChange={e => setRoomCode(e.target.value.toUpperCase().replace(/[^A-Z0-9]/g, '').slice(0, 8))} placeholder="Например, A1B2C3D4" maxLength={8} />
        <button type="button" className="join" disabled={joiningByCode || roomCode.trim().length < 4} onClick={joinByCode}>{joiningByCode ? 'Входим…' : 'Подключиться'}</button>
      </div>
    </section>
    <section className="section-head"><div><div className="eyebrow">OPEN NOW</div><h2>Открытые столы</h2></div><span className="count">{rooms.length} комнат</span></section>
    {loading ? <div className="empty">Загружаем комнаты…</div> : rooms.length ? rooms.map(room=><div className="room-row" key={room.id}><div className="room-avatar">♣</div><div className="room-info"><b>{room.title}</b><small>{room.players}/{room.max_players} игроков · {room.status}</small></div><button type="button" className="join" onClick={() => joinRoom(room)}>Войти</button></div>) : <div className="empty">Пока нет открытых комнат. Создай первую!</div>}
    {error && <div className="error" role="status">{error}</div>}
    <footer>ALASKA 21 <span>ИГРАЙ ОТВЕТСТВЕННО · ДЕМО-ОЧКИ</span></footer>
  </main>;
}
