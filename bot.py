import json, os, re, subprocess, tempfile, time
import imageio_ffmpeg
import requests
from bs4 import BeautifulSoup

WEBHOOK = os.environ["WEBHOOK"]
CANAIS = ["FutebolBrasileirao77"]  # sem @ e sem https://t.me/
ESTADO = "enviados.json"
LIMITE = 10 * 1024 * 1024  # limite de upload do Discord sem boost
PRIMEIRA_VEZ = 5           # posts por canal na estreia
PROPAGANDA = re.compile(r"\b(bet|bets|cassino|tigrinho|aposta\w*)\b", re.I)


def texto_do_post(msg):
    caixa = msg.select_one(".js-message_text")
    if not caixa:
        return ""
    for quebra in caixa.select("br"):
        quebra.replace_with("\n")
    return caixa.get_text().strip()


def midias(msg):
    urls = []
    for foto in msg.select(".tgme_widget_message_photo_wrap"):
        achou = re.search(r"background-image:url\('(.+?)'\)", foto.get("style", ""))
        if achou:
            urls.append((achou.group(1), "jpg"))
    for video in msg.select("video[src]"):
        urls.append((video["src"], "mp4"))
    return list(dict.fromkeys(urls))[:10]  # remove repetidos, mantendo a ordem


def comprimir(dados, espaco):
    """Tenta deixar o vídeo menor que 'espaco'. Devolve None se não conseguir."""
    with tempfile.TemporaryDirectory() as pasta:
        entrada, saida = f"{pasta}/in.mp4", f"{pasta}/out.mp4"
        with open(entrada, "wb") as f:
            f.write(dados)
        for largura, crf in [(720, 30), (480, 34)]:
            try:
                subprocess.run(
                    [imageio_ffmpeg.get_ffmpeg_exe(), "-y", "-loglevel", "error",
                     "-i", entrada, "-vf", f"scale='min({largura},iw)':-2",
                     "-c:v", "libx264", "-crf", str(crf), "-pix_fmt", "yuv420p",
                     "-c:a", "aac", "-b:a", "96k", saida],
                    check=True, timeout=600)
            except subprocess.SubprocessError:
                return None
            if os.path.getsize(saida) <= espaco:
                with open(saida, "rb") as f:
                    return f.read()
    return None


def discord(**kwargs):
    for _ in range(3):
        r = requests.post(WEBHOOK, timeout=60, **kwargs)
        if r.status_code != 429:  # 429 = enviando rápido demais
            break
        time.sleep(float(r.json().get("retry_after", 5)) + 1)
    if not r.ok:
        # não imprime a URL, para o webhook não vazar no log
        raise SystemExit(f"Discord recusou o envio: {r.status_code} {r.text[:200]}")
    time.sleep(2)


def enviar(post, msg, texto):
    link = f"https://t.me/{post}"
    arquivos, total, faltou = {}, 0, False
    for i, (url, ext) in enumerate(midias(msg)):
        dados = requests.get(url, timeout=60)
        dados.raise_for_status()
        conteudo = dados.content
        if ext == "mp4" and total + len(conteudo) > LIMITE:
            conteudo = comprimir(conteudo, LIMITE - total)
        if conteudo and total + len(conteudo) <= LIMITE:
            total += len(conteudo)
            arquivos[f"files[{i}]"] = (f"noticia{i}.{ext}", conteudo)
        else:
            faltou = True

    sem_video = msg.select_one(".tgme_widget_message_video_player") and not msg.select_one("video[src]")
    if faltou or sem_video:
        texto = f"{texto[:1800]}\n\nVídeo/mídia completa: <{link}>".strip()

    # o Discord aceita até 2000 caracteres por mensagem
    partes = [texto[i:i + 1900] for i in range(0, len(texto), 1900)] or [""]
    for n, parte in enumerate(partes):
        corpo = {"content": parte, "allowed_mentions": {"parse": []}}
        if n == len(partes) - 1 and arquivos:
            discord(data={"payload_json": json.dumps(corpo)}, files=arquivos)
        elif parte:
            discord(json=corpo)


try:
    with open(ESTADO) as f:
        enviados = json.load(f)
except FileNotFoundError:
    enviados = {}

for canal in CANAIS:
    r = requests.get(f"https://t.me/s/{canal}", timeout=30)
    r.raise_for_status()
    msgs = BeautifulSoup(r.text, "html.parser").select(".tgme_widget_message[data-post]")
    if not msgs:
        print(f"{canal}: nenhum post encontrado (sem prévia?)")
        continue

    ultimo = enviados.get(canal)
    numero = lambda m: int(m["data-post"].split("/")[-1])
    novos = [m for m in msgs if ultimo is None or numero(m) > ultimo]
    if ultimo is None:
        novos = novos[-PRIMEIRA_VEZ:]

    for m in novos:
        texto = texto_do_post(m)
        if not PROPAGANDA.search(texto):
            enviar(m["data-post"], m, texto)
        enviados[canal] = numero(m)
        with open(ESTADO, "w") as f:
            json.dump(enviados, f)

    print(f"{canal}: {len(novos)} posts novos verificados")
