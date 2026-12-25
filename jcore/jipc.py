#!/usr/bin/env python3
"""
jipc - canal de mensagens entre os programas do JDev dentro do JDesk (Fase 3).

Como funciona
  * O JDesk sobe um servidor TCP em 127.0.0.1 (porta aleatória) e entrega aos panes
    as variáveis JDESK_SOCK="127.0.0.1:PORTA" e JDESK_TOKEN (segredo da sessão),
    além de JDESK_WS (workspace) e JDESK_PANE (nome do pane).
  * Quem QUER AVISAR alguém usa  enviar({...}) -> bool   (conexão curta, ~0,3 s).
  * Quem QUER RECEBER usa  Receptor("jfiles", callback).iniciar()  (thread; reconecta sozinho).
  * Fora do JDesk (sem JDESK_SOCK) tudo vira no-op: enviar() devolve False e Receptor
    não faz nada. Assim cada programa pode cair no comportamento antigo.

Mensagens (JSON, uma por linha)
  {"cmd":"open","path":"/x/a.py"}                 abre no JCode (ou no visualizador, por extensão)
  {"cmd":"open","path":"...","target":"jcode","focus":false}
  {"cmd":"focus","target":"jfiles"}               leva o foco do teclado para um pane
  {"cmd":"refresh","path":"/pasta"}               avisa todos os JFiles para relerem
Toda mensagem leva "token" (checado pelo servidor), "ws" e "de" (preenchidos aqui).

Barramento da sessão (jbus), independente do JDesk
  * Sobe com  python3 jcore/jipc.py barramento [--pai PID]  (o jwm-session faz isso; JBUS=0 desliga).
  * Endereço e token em $XDG_RUNTIME_DIR/jdev/jbus.json (0600).
  * registrar(nome, ...)  entra no registro;  quem()  lista;  abrir(path)  entrega com ack.
  * Ver quem está aberto:  python3 jcore/jipc.py quem
"""
from __future__ import annotations

import hmac
import fcntl
import itertools
import json
import os
import queue
import secrets
import signal
import socket
import stat
import sys
import threading
import time
from typing import Callable

LIMITE_LINHA = 65536
LIMITE_FILA = 256        # pedidos pendentes para o JDesk; passou disso, recusa (não cresce sem fim)
TEMPO_ENTREGA = 1.0      # um Receptor travado não pode congelar quem entrega (a thread do Tk)
TEMPO_ACK = 1.0          # quanto o barramento espera o programa confirmar um "open"


# ══════════════════════════════════════════════════════════════════════════════
#  Cliente
# ══════════════════════════════════════════════════════════════════════════════
def _destino():
    sock, tok = os.environ.get("JDESK_SOCK"), os.environ.get("JDESK_TOKEN")
    if not sock or not tok:
        return None
    host, _, porta = sock.rpartition(":")
    try:
        return host or "127.0.0.1", int(porta), tok
    except ValueError:
        return None


def disponivel() -> bool:
    """True se este processo foi iniciado por um JDesk."""
    return _destino() is not None


def _completar(msg: dict, tok: str) -> dict:
    m = dict(msg)
    m["token"] = tok
    m.setdefault("ws", os.environ.get("JDESK_WS"))
    m.setdefault("de", os.environ.get("JDESK_PANE"))
    return m


def _ler_linha(s: socket.socket) -> bytes:
    buf = b""
    while b"\n" not in buf and len(buf) < LIMITE_LINHA:
        parte = s.recv(4096)
        if not parte:
            break
        buf += parte
    return buf.split(b"\n", 1)[0]


def enviar(msg: dict, timeout: float = 0.3) -> bool:
    """Envia uma mensagem ao JDesk. True só se ele aceitou e entregou.
    Nunca levanta exceção e nunca bloqueia por mais que `timeout`."""
    d = _destino()
    if not d:
        return False
    host, porta, tok = d
    try:
        with socket.create_connection((host, porta), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall((json.dumps(_completar(msg, tok), ensure_ascii=False) + "\n").encode("utf-8"))
            resp = _ler_linha(s)
        return bool(resp) and bool(json.loads(resp).get("ok"))
    except Exception:
        return False


class Receptor:
    """Conecta ao JDesk, registra este programa pelo nome e chama ao_receber(msg)
    (em outra thread!) para cada mensagem. Reconecta se a conexão cair."""

    def __init__(self, nome: str, ao_receber: Callable[[dict], None],
                 destino: Callable = None, extra: dict = None):
        self.destino = destino or _destino
        self.extra = extra or {}
        self.nome = nome
        self.ao_receber = ao_receber
        self._parar = threading.Event()
        self._thread = None

    def iniciar(self) -> bool:
        if not self.destino() or self._thread:
            return False
        self._thread = threading.Thread(target=self._loop, daemon=True, name=f"jipc-{self.nome}")
        self._thread.start()
        return True

    def parar(self) -> None:
        self._parar.set()

    def _loop(self) -> None:
        while not self._parar.is_set():
            d = self.destino()
            if d:
                host, porta, tok = d
                try:
                    with socket.create_connection((host, porta), timeout=2) as s:
                        s.settimeout(None)
                        reg = _completar({**self.extra, "cmd": "register", "name": self.nome}, tok)
                        s.sendall((json.dumps(reg) + "\n").encode("utf-8"))
                        self._ler(s, tok)
                except OSError:
                    pass
            if self._parar.wait(1.0):  # tenta reconectar
                return

    def _ler(self, s: socket.socket, tok: str) -> None:
        buf = b""
        while not self._parar.is_set():
            parte = s.recv(4096)
            if not parte:
                return
            buf += parte
            if len(buf) > LIMITE_LINHA * 4:
                return
            while b"\n" in buf:
                linha, buf = buf.split(b"\n", 1)
                try:
                    msg = json.loads(linha)
                except ValueError:
                    continue
                if "cmd" not in msg:  # confirmação do registro etc.
                    continue
                if msg.get("ate") and time.time() > msg["ate"]:
                    continue  # pedido vencido: quem enviou já abriu por conta própria
                try:
                    estado = self.ao_receber(msg)
                except Exception:
                    estado = False
                if "id" in msg:  # o barramento espera confirmação; o JDesk não manda "id"
                    ack = {"cmd": "ack", "id": msg["id"], "token": tok,
                           "ok": estado is not False, "estado": estado or ""}
                    s.sendall((json.dumps(ack) + "\n").encode("utf-8"))


# ══════════════════════════════════════════════════════════════════════════════
#  Servidor (usado pelo JDesk)
# ══════════════════════════════════════════════════════════════════════════════
class Servidor:
    """Aceita conexões locais. Mensagens de comando vão para `self.fila` (o JDesk as
    consome na thread do Tk e responde com responder()). Registros de Receptor ficam
    em self.clientes, e entregar() empurra mensagens para eles."""

    def __init__(self):
        self.token = secrets.token_hex(16)
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.porta = self.sock.getsockname()[1]
        self.fila: "queue.Queue[tuple[dict, socket.socket]]" = queue.Queue()
        self.clientes: dict[tuple[str, str], socket.socket] = {}
        self.lock = threading.Lock()
        self.fechado = False

    def env(self) -> dict:
        return {"JDESK_SOCK": f"127.0.0.1:{self.porta}", "JDESK_TOKEN": self.token}

    def iniciar(self) -> None:
        threading.Thread(target=self._aceitar, daemon=True, name="jipc-server").start()

    def fechar(self) -> None:
        self.fechado = True
        try:
            self.sock.close()
        except OSError:
            pass
        with self.lock:
            for c in self.clientes.values():
                try:
                    c.close()
                except OSError:
                    pass
            self.clientes.clear()

    def _aceitar(self) -> None:
        while not self.fechado:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._atender, args=(conn,), daemon=True).start()

    def _atender(self, conn: socket.socket) -> None:
        registro = None
        buf = b""
        try:
            conn.settimeout(5)  # quem conecta e não fala nada não prende a thread
            while not self.fechado:
                parte = conn.recv(4096)
                if not parte:
                    break
                buf += parte
                if len(buf) > LIMITE_LINHA and b"\n" not in buf:
                    break
                while b"\n" in buf:
                    linha, buf = buf.split(b"\n", 1)
                    try:
                        msg = json.loads(linha)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict) or not hmac.compare_digest(
                            str(msg.get("token", "")), self.token):
                        return  # token errado: derruba a conexão
                    if msg.get("cmd") == "register":
                        registro = (str(msg.get("ws") or ""), str(msg.get("name") or ""))
                        with self.lock:
                            self.clientes[registro] = conn
                        self.responder(conn, True)
                        conn.settimeout(None)  # receptor fica pendurado esperando mensagens
                    elif self.fila.qsize() >= LIMITE_FILA:
                        self.responder(conn, False, "fila cheia")
                    else:
                        self.fila.put((msg, conn))
        except OSError:
            pass
        finally:
            if registro:
                with self.lock:
                    if self.clientes.get(registro) is conn:
                        del self.clientes[registro]
            try:  # sempre fecha: token errado, EOF, timeout ou receptor que caiu
                conn.close()
            except OSError:
                pass

    # ── chamadas feitas pela thread do Tk ──
    @staticmethod
    def responder(conn: socket.socket, ok: bool, erro: str = "") -> None:
        try:
            conn.sendall((json.dumps({"ok": ok, "erro": erro}) + "\n").encode("utf-8"))
        except OSError:
            pass

    def entregar(self, ws: str, nome: str, msg: dict) -> bool:
        """Empurra msg para o Receptor `nome` do workspace `ws`. False se não houver."""
        with self.lock:
            conn = self.clientes.get((str(ws), nome))
        if not conn:
            return False
        try:
            conn.settimeout(TEMPO_ENTREGA)
            conn.sendall((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            return True
        except OSError:
            with self.lock:
                if self.clientes.get((str(ws), nome)) is conn:
                    del self.clientes[(str(ws), nome)]
            return False

    def difundir(self, nome: str, msg: dict) -> int:
        """Entrega a todos os Receptores com esse nome (em qualquer workspace)."""
        with self.lock:
            alvos = [ws for (ws, n) in self.clientes if n == nome]
        return sum(1 for ws in alvos if self.entregar(ws, nome, msg))


# ══════════════════════════════════════════════════════════════════════════════
#  Barramento da sessão (jbus)
# ══════════════════════════════════════════════════════════════════════════════
def pasta_barramento() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR")
    # sem elogind (comum no Void + startx) não há XDG_RUNTIME_DIR: cai numa pasta 0700 em /tmp
    return os.path.join(base, "jdev") if base else f"/tmp/jdev-{os.getuid()}"


def _arquivo() -> str:
    return os.path.join(pasta_barramento(), "jbus.json")


def _pasta_segura(pasta: str) -> bool:
    """Só confia numa pasta real (não link), minha e fechada para os outros."""
    try:
        st = os.lstat(pasta)
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077


def destino_barramento():
    """(host, porta, token) do barramento, ou None."""
    if os.environ.get("JBUS") == "0" or not _pasta_segura(pasta_barramento()):
        return None
    try:
        fd = os.open(_arquivo(), os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(fd, encoding="utf-8") as f:
            st = os.fstat(f.fileno())
            if st.st_uid != os.getuid() or st.st_mode & 0o077:
                return None
            d = json.loads(f.read(4096))
        return "127.0.0.1", int(d["porta"]), str(d["token"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _pedir(msg: dict, timeout: float) -> dict:
    """Um pedido curto ao barramento. {} se não houver, falhar ou demorar."""
    d = destino_barramento()
    if not d:
        return {}
    host, porta, tok = d
    try:
        with socket.create_connection((host, porta), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall((json.dumps({**msg, "token": tok}, ensure_ascii=False) + "\n").encode("utf-8"))
            r = json.loads(_ler_linha(s))
        return r if isinstance(r, dict) else {}
    except Exception:
        return {}


def quem() -> list:
    """Programas registrados agora: [{name, pid, caps, tty, windowid, desde}, ...]."""
    return _pedir({"cmd": "list"}, 0.5).get("programas", [])


def abrir(path: str) -> str:
    """Manda abrir `path` em quem aceita "open". Devolve "aberto", "fila" ou "" (não entregou:
    abra você mesmo)."""
    r = _pedir({"cmd": "open", "path": os.path.abspath(os.path.expanduser(path))}, TEMPO_ACK + 0.5)
    return (r.get("estado") or "aberto") if r.get("ok") else ""


def registrar(nome: str, ao_receber: Callable = None, caps=()):
    """Entra no registro enquanto este processo viver. Devolve o Receptor (use .parar()) ou None."""
    try:
        tty = os.ttyname(0)
    except OSError:
        tty = ""
    extra = {"pid": os.getpid(), "caps": list(caps), "tty": tty,
             "windowid": os.environ.get("WINDOWID", "")}
    r = Receptor(nome, ao_receber or (lambda m: False), destino=destino_barramento, extra=extra)
    return r if r.iniciar() else None


def travar(nome: str):
    """Marca "este programa está rodando" até o processo morrer. None se outro já marcou."""
    pasta = pasta_barramento()
    try:
        os.makedirs(pasta, mode=0o700, exist_ok=True)
        if not _pasta_segura(pasta):
            return None
        fd = os.open(os.path.join(pasta, nome + ".lock"), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError:
        return None
    for _ in range(5):  # quem só está consultando segura o lock por um instante
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except OSError:
            time.sleep(0.02)
    os.close(fd)
    return None


def travado(nome: str) -> bool:
    try:
        fd = os.open(os.path.join(pasta_barramento(), nome + ".lock"), os.O_RDONLY)
    except OSError:
        return False
    try:
        fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except OSError:
        return True
    finally:
        os.close(fd)


def _pid_vivo(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


class Barramento(Servidor):
    """Mesmo socket/token/limites do Servidor, mas responde sozinho (não há laço do Tk)."""

    def __init__(self):
        super().__init__()
        self.registro: dict = {}   # conn -> dados do programa (em ordem de chegada)
        self.acks: dict = {}       # id -> (conn esperada, Event, resposta)
        self.ids = itertools.count(1)
        self.envio = threading.Lock()

    def programas(self) -> list:
        with self.lock:
            for conn, p in list(self.registro.items()):
                if not _pid_vivo(p["pid"]):
                    del self.registro[conn]
            return [dict(p) for p in self.registro.values()]

    def abrir_em_alguem(self, path: str):
        self.programas()  # descarta mortos
        with self.lock:
            alvo = next((c for c, p in self.registro.items() if "open" in p["caps"]), None)
        if alvo is None:
            return False, ""
        n, evento, resp = next(self.ids), threading.Event(), {}
        self.acks[n] = (alvo, evento, resp)
        msg = {"cmd": "open", "path": path, "id": n, "ate": time.time() + TEMPO_ACK}
        try:
            with self.envio:
                alvo.settimeout(TEMPO_ENTREGA)
                alvo.sendall((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
                alvo.settimeout(None)
            respondeu = evento.wait(TEMPO_ACK)
        except OSError:
            respondeu = False
        finally:
            self.acks.pop(n, None)
        if not respondeu:  # travado: sai do registro; se voltar, o Receptor se registra de novo
            with self.lock:
                self.registro.pop(alvo, None)
            try:
                alvo.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        return bool(resp.get("ok")), str(resp.get("estado", ""))

    def _atender(self, conn: socket.socket) -> None:
        buf = b""
        try:
            conn.settimeout(5)
            while not self.fechado:
                try:
                    parte = conn.recv(4096)
                except socket.timeout:
                    if conn in self.registro:  # o timeout curto do envio pode vazar para o recv
                        continue
                    break
                if not parte:
                    break
                buf += parte
                if len(buf) > LIMITE_LINHA and b"\n" not in buf:
                    break
                while b"\n" in buf:
                    linha, buf = buf.split(b"\n", 1)
                    if len(linha) > LIMITE_LINHA:
                        return
                    try:
                        msg = json.loads(linha)
                    except ValueError:
                        continue
                    if not isinstance(msg, dict) or not hmac.compare_digest(
                            str(msg.get("token", "")).encode(), self.token.encode()):
                        return
                    self._tratar(conn, msg)
        except OSError:
            pass
        finally:
            with self.lock:
                self.registro.pop(conn, None)
            try:
                conn.close()
            except OSError:
                pass

    def _tratar(self, conn: socket.socket, msg: dict) -> None:
        cmd = msg.get("cmd")
        if cmd == "register":
            try:
                p = {"name": str(msg["name"])[:64], "pid": int(msg["pid"]),
                     "caps": [str(c) for c in msg.get("caps", [])][:16],
                     "tty": str(msg.get("tty", "")), "windowid": str(msg.get("windowid", "")),
                     "desde": time.time()}
            except (KeyError, TypeError, ValueError):
                return self.responder(conn, False, "registro inválido")
            with self.lock:
                if len(self.registro) >= LIMITE_FILA:
                    return self.responder(conn, False, "registro cheio")
                self.registro[conn] = p
            self.responder(conn, True)
            conn.settimeout(None)
        elif cmd == "ack":
            espera = self.acks.get(msg.get("id"))
            if espera and espera[0] is conn:
                espera[2].update(msg)
                espera[1].set()
        elif cmd == "list":
            conn.sendall((json.dumps({"ok": True, "programas": self.programas()}) + "\n").encode())
        elif cmd == "open" and msg.get("path"):
            ok, estado = self.abrir_em_alguem(str(msg["path"]))
            conn.sendall((json.dumps({"ok": ok, "estado": estado}) + "\n").encode())
        else:
            self.responder(conn, False, "comando desconhecido")


def servir(pai: int = 0) -> int:
    """Roda o barramento até o processo `pai` (a sessão) morrer. Uma instância por usuário."""
    pasta = pasta_barramento()
    os.makedirs(pasta, mode=0o700, exist_ok=True)
    if not _pasta_segura(pasta):
        print(f"jbus: {pasta} não é uma pasta privada minha; não subo", file=sys.stderr)
        return 1
    # o lock é solto pelo kernel quando o dono morre: arquivo velho nunca engana
    trava = os.open(os.path.join(pasta, "jbus.lock"), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(trava, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("jbus: já há um barramento vivo", file=sys.stderr)
        return 0
    bus = Barramento()
    tmp = f"{_arquivo()}.{os.getpid()}"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        json.dump({"porta": bus.porta, "token": bus.token, "pid": os.getpid()}, f)
    os.replace(tmp, _arquivo())
    parar = threading.Event()
    for sinal in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sinal, lambda *_: parar.set())
    bus.iniciar()
    try:
        while not parar.wait(2.0):
            if pai and not _pid_vivo(pai):
                break
    finally:
        try:
            os.unlink(_arquivo())
        except OSError:
            pass
        bus.fechar()
    return 0


def main(argv) -> int:
    uso = "uso: jcore/jipc.py barramento [--pai PID] | quem"
    if argv[:1] in (["-h"], ["--help"]):
        print(uso)
        return 0
    if argv[:1] == ["barramento"]:
        pai = 0
        if argv[1:2] == ["--pai"]:
            valor = argv[2] if len(argv) > 2 else ""
            # pid_t é de 32 bits: acima disso o os.kill levantaria OverflowError no laço do barramento
            if not (valor.isascii() and valor.isdigit() and 0 < int(valor) <= 0x7FFFFFFF):
                print(f"jipc: --pai precisa de um PID inteiro positivo (recebi {valor!r})", file=sys.stderr)
                return 2
            pai = int(valor)
        return servir(pai)
    if argv == ["quem"]:
        if not _pedir({"cmd": "list"}, 0.5).get("ok"):
            print("jbus: barramento desligado")
            return 1
        for p in quem():
            print(f"{p['name']:8} pid={p['pid']:<7} {p['tty']:12} {' '.join(p['caps'])}")
        return 0
    print(uso, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
