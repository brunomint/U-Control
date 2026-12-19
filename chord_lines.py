"""Porta em Python de static/js/chord_lines.js — o necessário pra gerar a
cifra no servidor: o PDF de impressão (/view/<id>/print — WeasyPrint não
roda JavaScript) e as cifras da versão simples (/lite/cifra/<id>, para
navegador antigo).

Mantém a MESMA lógica do arquivo JS de propósito — qualquer correção
feita lá (ex: o achado real sobre barras de compasso "|") também deve
ser replicada aqui pra não dessincronizar o texto exibido na tela do
que sai impresso. Ver o comentário no topo do .js pra contexto completo
(classificação por linha inteira, estilo Quelea)."""
import html
import re

CHORD_MAP = {
    'C': 0, 'C#': 1, 'Db': 1, 'D': 2, 'D#': 3, 'Eb': 3, 'E': 4, 'F': 5,
    'F#': 6, 'Gb': 6, 'G': 7, 'G#': 8, 'Ab': 8, 'A': 9, 'A#': 10, 'Bb': 10, 'B': 11,
}

# Mistura sustenido/bemol por nota, mesma convenção do .js.
CHORD_NAMES = ['C', 'C#', 'D', 'Eb', 'E', 'F', 'F#', 'G', 'Ab', 'A', 'Bb', 'B']

# Grafia pelo tom de destino — mesma regra de namesForKey() no .js (tons de
# sustenido com #, "E/G#" em Mi; tons de bemol com b; Dó/Lá menor = mistura).
SHARP_NAMES = ['C', 'C#', 'D', 'D#', 'E', 'F', 'F#', 'G', 'G#', 'A', 'A#', 'B']
FLAT_NAMES = ['C', 'Db', 'D', 'Eb', 'E', 'F', 'Gb', 'G', 'Ab', 'A', 'Bb', 'B']
_SHARP_KEYS = {False: (7, 2, 9, 4, 11, 6), True: (4, 11, 6, 1, 8)}
_FLAT_KEYS = {False: (5, 10, 3, 8, 1), True: (2, 7, 0, 5, 10, 3)}


def _is_minor_suffix(rest):
    return bool(re.match(r'(?:m(?!aj)|-|ø)', rest))


def names_for_key(pitch, minor):
    if pitch in _SHARP_KEYS[minor]:
        return SHARP_NAMES
    if pitch in _FLAT_KEYS[minor]:
        return FLAT_NAMES
    return CHORD_NAMES

# Mesma regra de CHORD_TOKEN_REGEX no .js (notação brasileira e de jazz)
CHORD_TOKEN_REGEX = re.compile(
    r'^[A-G][#b]?(?:maj|Maj|min|mi|m|M|dim|aug|sus|add|Δ|ø|°|º|o(?=7)|\+|-)?(?:[0-9]+|M|maj[0-9]*|Maj[0-9]*|Δ[0-9]*|sus[0-9]*|add[0-9]+|alt|[#b+\-][0-9]+|[+\-°øº]|\((?:add|maj|M)?[#b+\-]?[0-9]+[+\-]?(?:[/,](?:add|maj|M)?[#b+\-]?[0-9]+[+\-]?)*\)|\/[0-9]+)*(?:\/[A-G][#b]?)?$'
)

_CHORD_BASE_REGEX = re.compile(r'^([A-G][#b]?)(.*)$')
_BASS_REGEX = re.compile(r'(/)([A-G][#b]?)')

# Acorde isolado entre barras de compasso, fora de linha de cifra
# (ex.: "algumas palavras | A | mais palavras") — mesmo regex de
# renderChords() em view_song.html.
_BARLINE_CHORD_REGEX = re.compile(
    r'\|\s*([A-G][#b]?(?:m|min|maj|M|sus|dim|aug|add|°|º)?(?:7M|7|9|11|13|6)?[0-9]*\+?(?:/[A-G][#b]?)?)\s*\|'
)


def transpose_chord(chord, semitones, names=None):
    match = _CHORD_BASE_REGEX.match(chord)
    if not match:
        return chord
    base_note, modifiers = match.group(1), match.group(2)
    base_index = CHORD_MAP.get(base_note)
    if base_index is None:
        return chord
    new_index = (base_index + semitones) % 12
    if names is None:
        names = names_for_key(new_index, _is_minor_suffix(modifiers))
    transposed_base = names[new_index]

    def _bass_sub(m):
        bass_index = CHORD_MAP.get(m.group(2))
        if bass_index is None:
            return m.group(0)
        return m.group(1) + names[(bass_index + semitones) % 12]

    return transposed_base + _BASS_REGEX.sub(_bass_sub, modifiers)


def _names_for_block(content, semitones):
    """Grafia de um bloco transposto, pelo 1º acorde dele (namesForBlock no .js)."""
    for line in content.split('\n'):
        if is_chord_line(line):
            tokens = chord_tokens(line) or []
            if tokens:
                match = _CHORD_BASE_REGEX.match(tokens[0])
                if match and match.group(1) in CHORD_MAP:
                    pitch = (CHORD_MAP[match.group(1)] + semitones) % 12
                    return names_for_key(pitch, _is_minor_suffix(match.group(2)))
                break
    return CHORD_NAMES


def _chord_token(raw):
    tok = raw.lstrip('(')
    while tok:
        if CHORD_TOKEN_REGEX.match(tok):
            return tok
        if not tok.endswith(')'):
            return None
        tok = tok[:-1]
    return None


def chord_tokens(line):
    """Tokens de acorde já limpos, ou None se algum não for acorde — mesma
    lógica de chordTokens() no .js (parênteses só saem quando soltos em
    volta do acorde; "C7M(9)" é um acorde só; hífen solto ou ligando
    acordes "G-D" separa, hífen do acorde "C-7"/"F#7(5-)" fica)."""
    cleaned = re.sub(r'[xX][0-9]+', '', line.strip())
    cleaned = re.sub(r'[0-9]+[xX]', '', cleaned)
    cleaned = cleaned.replace('|', ' ')
    tokens = []
    for raw in cleaned.split():
        if re.fullmatch(r'[()\-–—]+', raw):
            continue
        tok = _chord_token(raw)
        if tok:
            tokens.append(tok)
            continue
        parts = [_chord_token(p) for p in re.split(r'[\-–—]', raw) if p]
        if '-' in raw and parts and all(parts):
            tokens.extend(parts)
            continue
        return None
    return tokens


def is_chord_line(line):
    trimmed = line.strip()
    if not trimmed:
        return False
    if re.search(r'//chords$', trimmed, re.IGNORECASE):
        return True
    if re.search(r'//lyrics$', trimmed, re.IGNORECASE):
        return False
    return bool(chord_tokens(trimmed))


def _split_preserving_spaces(rest):
    """Espelha JS `rest.split(/(\\s+)/)` — mantém os separadores de
    espaço como itens próprios da lista, pra preservar o alinhamento
    exato da cifra em cima da sílaba certa da letra."""
    return re.split(r'(\s+)', rest)


def transpose_line(line, semitones, names=None):
    """Mesma lógica de transposeLine() no .js: cada acorde começa na MESMA
    coluna de antes (em cima da mesma sílaba), mesmo que o nome mude de
    tamanho ("Bm7" → "F#m7"); se não couber, fica um espaço depois do
    anterior. Antes só trocava o texto e a cifra escorregava para o lado."""
    saida = ''
    for m in re.finditer(r'\S+', line):
        transposto = transpose_chord(m.group(0), semitones, names)
        inicio = max(m.start(), len(saida) + 1) if saida else m.start()
        saida += ' ' * (inicio - len(saida)) + transposto
    return saida


def transpose_block_content(content, semitones):
    if not semitones:
        return content
    names = _names_for_block(content, semitones)
    lines = content.split('\n')
    return '\n'.join(
        line if not is_chord_line(line) else transpose_line(line, semitones, names)
        for line in lines
    )


def highlight_chord_tokens_html(line):
    """Envolve cada token da linha em <span class="chord">, escapando
    HTML (diferente do .js, que não escapa por já saber que o texto vem
    de dentro de um <pre> mostrado como innerHTML — aqui o texto vem
    direto do banco, então precisa escapar pra não virar injeção)."""
    leading = re.match(r'^\s*', line).group(0)
    rest = line[len(leading):]
    parts = _split_preserving_spaces(rest)
    out = []
    for part in parts:
        if part == '' or part.isspace():
            out.append(part)
        else:
            out.append(f'<span class="chord">{html.escape(part)}</span>')
    return leading + ''.join(out)


def split_bracket_subsections(text):
    """Divide o texto de uma seção em sub-blocos, cada um opcionalmente
    precedido por uma linha marcadora "[Nome]" (ex.: uma seção "Refrão"
    cujo corpo tem "[Bis]" no meio) — mesma lógica do loop Jinja em
    view_song.html (linhas ~980-1018): colapsa linhas em branco extras
    dentro de um mesmo bloco (no máximo uma linha vazia entre trechos),
    e um marcador sempre fecha o bloco anterior e abre um novo com esse
    título. Devolve uma lista de {'heading': str|None, 'text': str}."""
    lines = text.split('\n')
    blocks = []
    current_lines = []
    current_heading = None
    last_was_empty = False

    def flush():
        clean = []
        for line in current_lines:
            if line.strip() or (clean and clean[-1].strip()):
                clean.append(line)
        if clean:
            blocks.append({'heading': current_heading, 'text': '\n'.join(clean)})

    for line in lines:
        stripped = line.strip()
        if stripped.startswith('[') and stripped.endswith(']') and len(stripped) > 1:
            flush()
            current_lines = []
            current_heading = stripped[1:-1]
            last_was_empty = False
        else:
            if stripped:
                current_lines.append(line)
                last_was_empty = False
            elif current_lines and not last_was_empty:
                current_lines.append('')
                last_was_empty = True
    flush()
    return blocks


def _process_lines(lines):
    """Recebe linhas JÁ transpostas e devolve o HTML de cada uma
    (comentário, cifra inteira realçada, ou texto normal com eventual
    acorde isolado entre barras de compasso) — um item da lista por
    linha de entrada, mesma ordem."""
    processed = []
    for line in lines:
        if line.strip().startswith('//'):
            processed.append(f'<span class="comment-line">{html.escape(line)}</span>')
            continue
        if is_chord_line(line):
            processed.append(highlight_chord_tokens_html(line))
            continue
        escaped = html.escape(line)
        escaped = _BARLINE_CHORD_REGEX.sub(
            lambda m: f'<span class="chord">|</span> <span class="chord">{html.escape(m.group(1))}</span> <span class="chord">|</span>',
            escaped,
        )
        processed.append(escaped)
    return processed


def render_cifra_html(content, semitones=0):
    """Pega o texto puro de uma seção (letra+cifra intercalada) e
    devolve HTML pronto pra ir dentro de um <pre> — mesma lógica de
    renderChords() em view_song.html: transpõe se necessário, realça
    linha de cifra inteira, linha de comentário ("//"), e acorde isolado
    entre barras de compasso fora de linha de cifra."""
    lines = transpose_block_content(content, semitones).split('\n')
    return '\n'.join(_process_lines(lines))


def render_cifra_html_pares(content, semitones=0):
    """Mesma renderização de render_cifra_html(), mas agrupada em pares
    cifra+letra — cada par (uma linha de cifra inteira + a linha de
    letra que vem logo em seguida) ou linha solta (quando não forma
    par) vira um <div class="par"> com break-inside:avoid próprio (ver
    .par no CSS de view_song_print.html). Permite ao WeasyPrint cortar
    a PÁGINA entre um par e o próximo sem nunca separar uma cifra da
    letra dela — mesma lógica de prepararParesDeLinha() em
    view_song.html (caminho do Chrome), espelhada aqui pro caminho do
    WeasyPrint (pedido explícito do usuário, com exemplo real,
    2026-09-20: antes a seção inteira era um bloco indivisível e
    desperdiçava espaço quando não cabia inteira na página)."""
    lines = transpose_block_content(content, semitones).split('\n')
    processed = _process_lines(lines)
    grupos = []
    i = 0
    while i < len(lines):
        proxima = lines[i + 1] if i + 1 < len(lines) else None
        forma_par = (
            is_chord_line(lines[i])
            and proxima is not None
            and proxima.strip() != ''
            and not is_chord_line(proxima)
        )
        if forma_par:
            grupos.append(processed[i] + '\n' + processed[i + 1])
            i += 2
        else:
            grupos.append(processed[i])
            i += 1
    # Sem '\n' entre os <div class="par">: dentro de um <pre> (white-space
    # preservado) cada quebra de linha entre os blocos virava uma LINHA EM
    # BRANCO visível no PDF, desperdiçando espaço entre cada par cifra+letra
    # (bug relatado com o PDF "Maravilhosa Graça", 2026-12-19). O espaço
    # entre pares agora vem só do margin-bottom de .par no CSS.
    return ''.join(f'<div class="par">{g}</div>' for g in grupos)


def describe_key(chord):
    """Tom de um acorde: só a nota e maior/menor ("C#m7" → "C#m") — describeKey() no .js."""
    match = _CHORD_BASE_REGEX.match(chord or '')
    if not match:
        return None
    return match.group(1) + ('m' if _is_minor_suffix(match.group(2)) else '')


def first_chord_token(textos):
    """Primeiro acorde de uma lista de textos (palpite do tom) — detectFirstChordToken() no .js."""
    for texto in textos:
        for line in (texto or '').split('\n'):
            if is_chord_line(line):
                tokens = chord_tokens(line) or []
                if tokens:
                    return tokens[0]
    return None


PARTITURA_MARKER = '🎼 PARTITURA_INTEGRADA'


def secoes_cifra(sections, semitones=0, pares=False, nota_partitura='(partitura aqui — disponível só na tela)'):
    """Seções de uma música prontas para mostrar como cifra no servidor:
    lista de {'title', 'sem_partitura', 'html', 'texto'} ('texto' = o texto
    cru do bloco, para achar o tom). Partitura não vira imagem: a seção que
    é só partitura sai com sem_partitura=True; no meio do texto, vira a
    `nota_partitura`. "[Sub-título]" no texto abre um bloco novo.
    pares=True: HTML em pares cifra+letra (impressão, ver
    render_cifra_html_pares)."""
    render = render_cifra_html_pares if pares else render_cifra_html
    nota = (f'<div class="par"><span class="sem-partitura">{html.escape(nota_partitura)}</span></div>' if pares
            else f'<span class="sem-partitura">{html.escape(nota_partitura)}</span>')
    saida = []
    for section in sections or []:
        raw_title = (section.get('title') or '').strip()
        clean_title = raw_title.replace('[', '').replace(']', '').strip()
        section_text = '\n'.join(section.get('text') or [])
        section_text = section_text.replace('\r\n', '\n').replace('\r', '\n')

        if PARTITURA_MARKER in clean_title:
            # Seção que É a partitura inteira, sem letra junto
            saida.append({'title': clean_title.split('_')[0].strip() or None, 'sem_partitura': True, 'html': '', 'texto': ''})
            continue

        if PARTITURA_MARKER in section_text:
            # Letra + partitura no meio do texto: só os trechos de texto,
            # com a nota onde a partitura ficaria
            parts = section_text.split(PARTITURA_MARKER + '_')
            chunks, textos = [], []
            for i, part in enumerate(parts):
                if i == 0:
                    if part.strip():
                        chunks.append(render(part, semitones))
                        textos.append(part)
                    continue
                j = 0
                while j < len(part) and part[j].isdigit():
                    j += 1
                remaining = part[j:].strip('\r\n')
                chunks.append(nota)
                if remaining.strip():
                    chunks.append(render(remaining, semitones))
                    textos.append(remaining)
            # Na impressão (pares=True) os chunks já são <div class="par">:
            # juntar com '\n\n' colocaria linhas em branco dentro do <pre>
            # (mesmo bug das linhas em branco entre pares). Na tela do lite
            # (pares=False) o '\n\n' é a separação desejada antes da nota.
            sep = '' if pares else '\n\n'
            saida.append({'title': clean_title or None, 'sem_partitura': False,
                          'html': sep.join(chunks), 'texto': '\n'.join(textos)})
            continue

        # Sem partitura; pode ter "[Sub-título]" dentro do texto. O primeiro
        # bloco herda o título da seção; os outros usam o marcador deles.
        subblocks = split_bracket_subsections(section_text)
        if not subblocks:
            saida.append({'title': clean_title or None, 'sem_partitura': False, 'html': '', 'texto': ''})
            continue
        first = True
        for block in subblocks:
            title = block['heading'] or (clean_title if first else None)
            saida.append({'title': title, 'sem_partitura': False,
                          'html': render(block['text'], semitones), 'texto': block['text']})
            first = False
    return saida
