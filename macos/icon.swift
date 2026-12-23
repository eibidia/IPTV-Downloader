// Draws the icon of the app in every size macOS asks for.
//   icon <folder>.iconset
// It is the drawing of iptv_downloader/web/icon.svg, 64 units wide, inside the margins of Apple's template.
import AppKit

func grey(_ level: CGFloat) -> NSColor {
    NSColor(srgbRed: level / 255, green: level / 255, blue: level / 255, alpha: 1)
}

func draw(_ pixels: Int) -> Data {
    let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels, bitsPerSample: 8,
                                  samplesPerPixel: 4, hasAlpha: true, isPlanar: false, colorSpaceName: .deviceRGB,
                                  bytesPerRow: 0, bitsPerPixel: 0)!
    NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: bitmap)

    let margin = CGFloat(pixels) * 100 / 1024
    let transform = NSAffineTransform()
    transform.translateX(by: margin, yBy: CGFloat(pixels) - margin)
    transform.scaleX(by: (CGFloat(pixels) - 2 * margin) / 64, yBy: -(CGFloat(pixels) - 2 * margin) / 64)
    transform.concat()

    grey(20).setFill()
    NSBezierPath(roundedRect: NSRect(x: 0, y: 0, width: 64, height: 64), xRadius: 14.4, yRadius: 14.4).fill()

    let arrow = NSBezierPath()
    let corners: [(CGFloat, CGFloat)] = [(29, 13), (35, 13), (35, 33.5), (43.4, 25.1), (47.6, 29.3), (32, 44.9),
                                         (16.4, 29.3), (20.6, 25.1), (29, 33.5)]
    arrow.move(to: NSPoint(x: corners[0].0, y: corners[0].1))
    for (x, y) in corners.dropFirst() { arrow.line(to: NSPoint(x: x, y: y)) }
    arrow.close()
    grey(255).setFill()
    arrow.fill()

    grey(95).setFill()
    NSRect(x: 14, y: 49, width: 36, height: 5).fill()
    grey(255).setFill()
    NSRect(x: 14, y: 49, width: 23, height: 5).fill()

    NSGraphicsContext.current?.flushGraphics()
    return bitmap.representation(using: .png, properties: [:])!
}

let folder = URL(fileURLWithPath: CommandLine.arguments[1])
for size in [16, 32, 128, 256, 512] {
    for (scale, suffix) in [(1, ""), (2, "@2x")] {
        try draw(size * scale).write(to: folder.appendingPathComponent("icon_\(size)x\(size)\(suffix).png"))
    }
}
