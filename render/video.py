"""KomaBeat frame-accurate compositor. Only filter constants and checked numbers enter the graph."""

import math

from common import W, ff, media, num, probe, require


def perspective(bounds):
    # FFmpeg's perspective filter counts its first input frame as one.
    # Interpolate the four crop boundaries continuously with a cosine ease.
    def coord(k):
        value = num(bounds[-1][k])
        for a, b in zip(bounds[-2::-1], bounds[:0:-1]):
            u = f"clip((in-1-{a[0]})/{b[0] - a[0]},0,1)"
            interp = f"{num(a[k])}+({num(b[k] - a[k])})*(1-cos(PI*{u}))*0.5"
            value = f"if(lt(in,{b[0] + 1}),{interp},{value})"
        return value

    left, right, top, bot = map(coord, (1, 2, 3, 4))
    return (
        f",perspective=x0='W*({left})':x1='W*({right})':x2='W*({left})':x3='W*({right})'"
        f":y0='H*({top})':y1='H*({top})':y2='H*({bot})':y3='H*({bot})'"
        ":sense=source:eval=frame:interpolation=cubic"
    )


def camera_filter(points):
    # x,y are normalized positions within available pan travel, not pixels.
    if not points or all(p[1] == 1 for p in points):
        return ""
    bounds = []
    for f, z, x, y in points:
        w = 1 / z
        left = (1 - w) * x
        top = (1 - w) * y
        bounds.append([f, left, left + w, top, top + w])
    return perspective(bounds)


def conform(c, n, w, h):
    start = c.get("in", 0)
    end = start + c["_take"]
    f = f"[0:V:0]setpts=PTS-STARTPTS,fps=24,trim=start_frame={start}:end_frame={end},settb=1/24,setpts=N"
    if c.get("retime"):
        # Source and output points denote boundaries. The right boundary is exclusive.
        # Add a single sentinel sample at the endpoint for fps, then discard it.
        pts = c["retime"]
        curve = str(pts[-1][0])
        for (out0, s0), (out1, s1) in zip(pts[-2::-1], pts[:0:-1]):
            curve = f"if(lt(N,{s1}),{out0}+(N-{s0})*{out1 - out0}/{s1 - s0},{curve})"
        f += f",tpad=stop_mode=clone:stop=1,settb=1/24000,setpts='round(1000*({curve}))',fps=24:round=near"
    f += f",trim=end_frame={n},settb=1/24,setpts=N"
    if c.get("view"):
        # Express source rectangles as fractions. Perspective clamps samples
        # beyond the image, useful for single-colour cycloramas only.
        bounds = []
        for fr, x, y, height in c["view"]:
            width = height * 9 / 16 / c["_ar"]
            bounds.append([fr, x - width * 0.5, x + width * 0.5, y - height * 0.5, y + height * 0.5])
        if "floor" in c:
            # Feather the bottom 1.4% of a neutral backdrop, then extend a plain floor.
            # In contrast to clamping, this never drags a cast shadow to the edge.
            for row in range(8):
                f += f",drawbox=x=0:y=ih-{8 - row}:w=iw:h={8 - row}:c=0x{c['floor']}@{num(0.06 + row * 0.047)}:t=fill"
            f += f",pad=iw:ih*2:0:0:0x{c['floor']}"
            bounds = [[fr, l, r, t * 0.5, b * 0.5] for fr, l, r, t, b in bounds]
        f += perspective(bounds)
        f += f",scale={w}:{h}:flags=lanczos:out_color_matrix=bt709:out_range=tv"
    else:
        f += (
            f",scale={w}:{h}:force_original_aspect_ratio=increase:force_divisible_by=2:"
            f"flags=lanczos:out_color_matrix=bt709:out_range=tv,crop={w}:{h}"
        )
    return f + ",setsar=1,format=yuv420p,setparams=colorspace=bt709:range=tv[v0]"


def tone(spec):
    ops = []
    if any(k in spec for k in ("lift", "contrast", "saturation")):
        ops.append(
            "eq=brightness={}:contrast={}:saturation={}".format(
                num(spec.get("lift", 0)), num(spec.get("contrast", 1)), num(spec.get("saturation", 1))
            )
        )
    if spec.get("warmth"):
        v = spec["warmth"]
        ops.append(
            f"colorbalance=rs={num(-v * 0.023)}:bs={num(v * 0.066)}:rm={num(v * 0.078)}:gm={num(v * 0.014)}:bm={num(-v * 0.057)}:rh={num(v * 0.065)}:bh={num(-v * 0.084)}:pl=1"
        )
    if spec.get("sharpness"):
        ops.append(f"unsharp=5:5:{num(spec['sharpness'])}:3:3:0")
    return "".join("," + f for f in ops)


def window(e, begin, n):
    local = e.get("at", 0) - begin
    return local, max(0, local), min(n, local + e["_n"])


def alpha_layer(nodes, args, e, i, begin, n, scale):
    local, a0, a1 = window(e, begin, n)
    args.extend(media(e["_p"]))
    width = max(2, round(e["size"] * scale / 2) * 2)
    skip = a0 - local
    nodes.append(
        f"[{i}:V:0]setpts=PTS-STARTPTS,fps=24,trim=start_frame={skip}:end_frame={skip + a1 - a0},"
        f"settb=1/24,setpts=N+{a0},format=rgba,scale={width}:{width}:flags=lanczos,format=rgba,"
        f"colorchannelmixer=aa={num(e.get('opacity', 1))}[fx{i}]"
    )

    def pos(axis):
        v = e[axis]
        new = e.get("end_" + axis, v)
        return f"{num(v * scale - width * 0.5)}+({num((new - v) * scale)})*clip((t*24-({local}))/{max(1, e['_n'] - 1)},0,1)"

    nodes.append(
        f"[v{i - 1}][fx{i}]overlay=x='{pos('x')}':y='{pos('y')}':eof_action=pass:"
        f"repeatlast=0:format=yuv420:alpha=straight:enable='between(n,{a0},{a1 - 1})'[v{i}]"
    )


def background_mask(nodes, k, j, w):
    blur = k.get("blur", 1.3) * w / W
    if "chroma" in k:
        # For near-white stages, skin and clothing can have a similar luminance
        # to the backdrop. Match the two chroma planes separately in BT.709.
        r, g, b = bytes.fromhex(k["rgb"])
        y = 0.2126 * r + 0.7152 * g + 0.0722 * b
        targets = [
            16 + y * (219 / 255),
            128 + (b - y) * (112 / (255 * (1 - 0.0722))),
            128 + (r - y) * (112 / (255 * (1 - 0.2126))),
        ]
        nodes.append(f"[sample{j}]format=yuv444p,extractplanes=y+u+v[my{j}][mu{j}][mv{j}]")
        for channel, center in zip("yuv", targets):
            tolerance = k.get("tolerance", 0.045) * 219 if channel == "y" else k["chroma"] * 224
            softness = k.get("softness", 0.035) * (219 if channel == "y" else 50)
            nodes.append(
                f"[m{channel}{j}]lut=y='255*clip(1-(abs(val-{num(center)})-{num(tolerance)})/{num(softness)},0,1)'[k{channel}{j}]"
            )
        nodes.append(f"[ku{j}][kv{j}]blend=all_mode=darken[uv{j}]")
        key = f"[ky{j}][uv{j}]blend=all_mode=darken,erosion"
    else:
        key = (
            f"[sample{j}]format=rgba,colorkey=0x{k['rgb']}:{num(k.get('tolerance', 0.045))}:"
            f"{num(k.get('softness', 0.035))},alphaextract,negate"
        )
    if blur:
        key += f",gblur=sigma={num(blur)}"
    nodes.append(key + f",format=gbrp[mask{j}]")


def plate_layer(nodes, args, e, i, j, begin, n, w, h):
    # Keep the source phase across cuts. Only decode the part needed for this shot.
    local, a0, a1 = window(e, begin, n)
    length = a1 - a0
    skip = a0 - local
    neutral = "white" if e["mode"] == "multiply" else "black"
    first = e.get("in", 0)
    fi = e.get("fade_in", 0)
    fo = e.get("fade_out", 0)
    # Fades use the plate's own time. If currently in a fade, seek back
    # to the start of that fade, not to the start of the entire sequence.
    fade_end = e["_n"] - fo
    pre = skip if skip < fi else max(0, skip - fade_end) if fo else 0
    shift = skip - pre
    offset = (first + shift) % e["_source"]
    loops = math.ceil((offset + pre + length) / e["_source"]) - 1
    if loops:
        args.extend(["-stream_loop", str(loops)])
    args.extend(media(e["_p"]))
    f = (
        f"[{i}:V:0]setpts=PTS-STARTPTS,fps=24,trim=start_frame={offset}:end_frame={offset + pre + length},"
        f"settb=1/24,setpts=N,scale={w}:{h}:flags=lanczos,setsar=1,format=gbrp"
    )
    if fi > skip:
        f += f",fade=t=in:s=0:n={fi}:c={neutral}"
    if fo and skip + length > fade_end:
        f += f",fade=t=out:s={fade_end - shift}:n={fo}:c={neutral}"
    if pre:
        f += f",trim=start_frame={pre},setpts=PTS-STARTPTS"
    x, y = [round(d * w / W) for d in e.get("shift", [0, 0])]
    if x or y:
        f += (
            f",pad={w + abs(x)}:{h + abs(y)}:{max(0, x)}:{max(0, y)}:color={neutral},"
            f"crop={w}:{h}:{max(0, -x)}:{max(0, -y)}"
        )
    if a0 or a1 < n:
        f += f",tpad=start={a0}:stop={n - a1}:color={neutral}"
    nodes.append(f + f",format=gbrp,settb=1/24,setpts=N[light{j}]")
    source = f"[p{j - 1}]"
    output = f"[p{j}]"
    if "key" in e:
        # The matte is computed from the unlit shot, before any earlier plate.
        background_mask(nodes, e["key"], j, w)
        nodes.append(source + f"split=2[hold{j}][source{j}]")
        source = f"[source{j}]"
        output = f"[lit{j}]"
    if e["mode"] == "replace":
        # Keep the shot on input A so timeline enable passes it through
        # outside the selected range. Normal mode weights A, not B.
        mix = f"normal:all_opacity={num(1 - e.get('opacity', 1))}:enable='between(n,{a0},{a1 - 1})'"
    else:
        mix = f"{e['mode']}:all_opacity={num(e.get('opacity', 1))}"
    nodes.append(f"{source}[light{j}]blend=all_mode={mix}:shortest=1{output}")
    if "key" in e:
        nodes.append(f"[hold{j}][lit{j}][mask{j}]maskedmerge[p{j}]")


def segment(c, n, plan, file, w, h):
    begin = c["_start"]
    args = media(c["_p"])
    nodes = [conform(c, n, w, h)]

    def visible(layer):
        _, a, b = window(layer, begin, n)
        return b > a and layer.get("opacity", 1) > 0

    fx = list(filter(visible, plan["fx"]))
    layers = list(filter(visible, plan["plates"]))
    require(len(fx) <= 30 and len(layers) <= 12, "1カットあたり透過30点、光と影12点以内にしてください。")
    for i, e in enumerate(fx, 1):
        alpha_layer(nodes, args, e, i, begin, n, w / W)
    cam = camera_filter(c.get("camera", []))
    source = f"[v{len(fx)}]settb=1/24,setpts=N" + cam
    if layers:
        samples = [f"[sample{j}]" for j, e in enumerate(layers, 1) if "key" in e]
        source += ",null"
        if samples:
            source += f",split={1 + len(samples)}"
        nodes.append(source + "[pre]" + "".join(samples))
        nodes.append("[pre]format=gbrp[p0]")
        for j, e in enumerate(layers, 1):
            plate_layer(nodes, args, e, len(fx) + j, j, begin, n, w, h)
        source = f"[p{len(layers)}]scale=iw:ih:out_color_matrix=bt709:out_range=tv"
    nodes.append(
        source + ",format=yuv420p" + tone(plan.get("grade", {})) + ",format=yuv420p,setsar=1[vout]"
    )
    draft = w < 720
    ff(
        *args,
        "-filter_complex",
        ";".join(nodes),
        "-map",
        "[vout]",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-crf",
        "21" if draft else "16",
        "-preset",
        "veryfast" if w <= 720 else "fast",
        "-maxrate",
        "18M" if w > 720 else "12M",
        "-bufsize",
        "20M" if w > 720 else "13M",
        "-pix_fmt",
        "yuv420p",
        "-r",
        "24",
        "-video_track_timescale",
        "24000",
        "-g",
        "48",
        "-sc_threshold",
        "0",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        file,
    )
    v = probe(file)["video"]
    require(int(v.get("nb_frames", 0)) == n, "カットの実フレーム数が一致しません " + c["file"])
    return len(layers) + len(fx)
