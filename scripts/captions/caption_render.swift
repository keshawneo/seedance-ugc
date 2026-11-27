// Renders caption cards to transparent PNGs with CoreText.
// Usage: caption-render <spec.json>
//
// spec = {
//   "width": 1080, "height": 1920,
//   "style": {...},                     // see ugc/captions.py DEFAULT_STYLE
//   "cards": [{"out": "/abs/0001.png", "words": ["Okay", "so"], "active": 1}]
// }
// A card with no words is written as a fully transparent image.

import AppKit
import CoreText
import Foundation
import ImageIO
import UniformTypeIdentifiers

struct Style: Decodable {
    var font: String
    var size: Double
    var weight: String
    var color: String
    var highlight: String
    var highlight_text: String
    var active_style: String      // "color" or "box"
    var stroke: String
    var stroke_width: Double
    var shadow: Bool
    var y: Double                 // centre of the text block, 0 top to 1 bottom
    var max_width: Double         // fraction of the frame width
    var line_spacing: Double
    var uppercase: Bool
    var box_padding: Double
    var box_radius: Double
}

struct Card: Decodable {
    var out: String
    var words: [String]
    var active: Int?
}

struct Spec: Decodable {
    var width: Int
    var height: Int
    var style: Style
    var cards: [Card]
}

func color(_ hex: String) -> CGColor {
    var s = hex.trimmingCharacters(in: .whitespaces)
    if s.hasPrefix("#") { s.removeFirst() }
    var v: UInt64 = 0
    Scanner(string: s).scanHexInt64(&v)
    let hasAlpha = s.count == 8
    let r = Double((v >> (hasAlpha ? 24 : 16)) & 0xff) / 255
    let g = Double((v >> (hasAlpha ? 16 : 8)) & 0xff) / 255
    let b = Double((v >> (hasAlpha ? 8 : 0)) & 0xff) / 255
    let a = hasAlpha ? Double(v & 0xff) / 255 : 1
    return CGColor(srgbRed: r, green: g, blue: b, alpha: a)
}

func makeFont(_ st: Style) -> CTFont {
    if !st.font.isEmpty, let f = NSFont(name: st.font, size: st.size) {
        return f as CTFont
    }
    let weights: [String: NSFont.Weight] = [
        "regular": .regular, "medium": .medium, "semibold": .semibold,
        "bold": .bold, "heavy": .heavy, "black": .black,
    ]
    return NSFont.systemFont(ofSize: st.size, weight: weights[st.weight] ?? .heavy) as CTFont
}

func line(_ text: String, _ font: CTFont) -> CTLine {
    let attrs: [NSAttributedString.Key: Any] = [
        NSAttributedString.Key(kCTFontAttributeName as String): font,
        NSAttributedString.Key(kCTForegroundColorFromContextAttributeName as String): true,
    ]
    return CTLineCreateWithAttributedString(NSAttributedString(string: text, attributes: attrs))
}

func width(_ l: CTLine) -> Double {
    Double(CTLineGetTypographicBounds(l, nil, nil, nil))
}

func writePNG(_ image: CGImage, _ path: String) throws {
    let url = URL(fileURLWithPath: path) as CFURL
    guard let dest = CGImageDestinationCreateWithURL(url, UTType.png.identifier as CFString, 1, nil) else {
        throw NSError(domain: "caption", code: 1, userInfo: [NSLocalizedDescriptionKey: "cannot write \(path)"])
    }
    CGImageDestinationAddImage(dest, image, nil)
    if !CGImageDestinationFinalize(dest) {
        throw NSError(domain: "caption", code: 2, userInfo: [NSLocalizedDescriptionKey: "cannot finalise \(path)"])
    }
}

func render(_ card: Card, _ spec: Spec, _ font: CTFont) throws {
    let st = spec.style
    let W = spec.width, H = spec.height
    guard let ctx = CGContext(
        data: nil, width: W, height: H, bitsPerComponent: 8, bytesPerRow: 0,
        space: CGColorSpace(name: CGColorSpace.sRGB)!,
        bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
    ) else { throw NSError(domain: "caption", code: 3) }
    ctx.clear(CGRect(x: 0, y: 0, width: W, height: H))

    if !card.words.isEmpty {
        let words = card.words.map { st.uppercase ? $0.uppercased() : $0 }
        let lines = words.map { line($0, font) }
        let space = width(line(" ", font))
        let maxW = Double(W) * st.max_width

        // Greedy wrap into rows of word indices.
        var rows: [[Int]] = [[]]
        var rowW = 0.0
        for (i, l) in lines.enumerated() {
            let w = width(l)
            let add = rows[rows.count - 1].isEmpty ? w : rowW + space + w
            if add > maxW && !rows[rows.count - 1].isEmpty {
                rows.append([i]); rowW = w
            } else {
                rows[rows.count - 1].append(i); rowW = add
            }
        }

        let ascent = Double(CTFontGetAscent(font)), descent = Double(CTFontGetDescent(font))
        let rowH = (ascent + descent) * st.line_spacing
        let blockH = rowH * Double(rows.count)
        // CoreGraphics origin is bottom-left; y in the style is from the top.
        let centreY = Double(H) * (1 - st.y)
        var baseline = centreY + blockH / 2 - ascent

        ctx.setLineJoin(.round)
        for row in rows {
            let rw = row.enumerated().reduce(0.0) { acc, e in acc + width(lines[e.element]) + (e.offset > 0 ? space : 0) }
            var x = (Double(W) - rw) / 2
            for i in row {
                let l = lines[i]
                let w = width(l)
                let isActive = card.active == i
                if isActive && st.active_style == "box" {
                    let pad = st.box_padding
                    let rect = CGRect(x: x - pad, y: baseline - descent - pad * 0.6,
                                      width: w + pad * 2, height: ascent + descent + pad * 1.2)
                    ctx.setFillColor(color(st.highlight))
                    ctx.addPath(CGPath(roundedRect: rect, cornerWidth: st.box_radius, cornerHeight: st.box_radius, transform: nil))
                    ctx.fillPath()
                }
                ctx.textPosition = CGPoint(x: x, y: baseline)
                if st.stroke_width > 0 && !(isActive && st.active_style == "box") {
                    ctx.saveGState()
                    if st.shadow {
                        ctx.setShadow(offset: CGSize(width: 0, height: -st.size * 0.04), blur: st.size * 0.12,
                                      color: CGColor(srgbRed: 0, green: 0, blue: 0, alpha: 0.45))
                    }
                    ctx.setTextDrawingMode(.stroke)
                    ctx.setLineWidth(st.stroke_width * 2)
                    ctx.setStrokeColor(color(st.stroke))
                    CTLineDraw(l, ctx)
                    ctx.restoreGState()
                    ctx.textPosition = CGPoint(x: x, y: baseline)
                }
                ctx.setTextDrawingMode(.fill)
                let fill: String
                if isActive {
                    fill = st.active_style == "box" ? st.highlight_text : st.highlight
                } else {
                    fill = st.color
                }
                ctx.setFillColor(color(fill))
                CTLineDraw(l, ctx)
                x += w + space
            }
            baseline -= rowH
        }
    }
    guard let image = ctx.makeImage() else { throw NSError(domain: "caption", code: 4) }
    try writePNG(image, card.out)
}

let args = CommandLine.arguments
guard args.count == 2 else {
    FileHandle.standardError.write("usage: caption-render <spec.json>\n".data(using: .utf8)!)
    exit(64)
}
do {
    let data = try Data(contentsOf: URL(fileURLWithPath: args[1]))
    let spec = try JSONDecoder().decode(Spec.self, from: data)
    let font = makeFont(spec.style)
    for card in spec.cards {
        try render(card, spec, font)
    }
} catch {
    FileHandle.standardError.write("caption-render: \(error)\n".data(using: .utf8)!)
    exit(1)
}
