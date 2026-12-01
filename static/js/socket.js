const INITIAL_RETRY_DELAY_MS = 1_000;
const MAX_RETRY_DELAY_MS = 30_000;

export function socketUrl() {
  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  return `${scheme}://${location.host}/api/socket`;
}

export function connectSocket({ onEvent, onStatus = () => {} }) {
  let retryDelay = INITIAL_RETRY_DELAY_MS;
  let retryTimer;
  let socket;
  let stopped = false;

  const open = () => {
    socket = new WebSocket(socketUrl());
    socket.addEventListener('open', () => {
      retryDelay = INITIAL_RETRY_DELAY_MS;
      onStatus('connected');
    });
    socket.addEventListener('message', (message) => {
      const { event, data } = JSON.parse(message.data);
      onEvent(event, data);
    });
    socket.addEventListener('close', () => {
      onStatus('disconnected');
      if (!stopped) {
        retryTimer = setTimeout(open, retryDelay);
        retryDelay = Math.min(retryDelay * 2, MAX_RETRY_DELAY_MS);
      }
    });
  };

  open();
  return () => {
    stopped = true;
    clearTimeout(retryTimer);
    socket.close();
  };
}
