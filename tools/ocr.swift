// OCR ảnh bằng Vision của macOS: ocr <ảnh> [ngôn ngữ,…] (mặc định vi-VN,en-US; dò sub Trung: zh-Hans,zh-Hant).
// In mỗi dòng: y_top<TAB>x_left<TAB>width<TAB>height<TAB>text (toạ độ pixel, gốc trên-trái).
import Foundation
import Vision
import AppKit

let path = CommandLine.arguments[1]
guard let img = NSImage(contentsOfFile: path),
      let cg = img.cgImage(forProposedRect: nil, context: nil, hints: nil) else {
    FileHandle.standardError.write("cannot load \(path)\n".data(using: .utf8)!); exit(1)
}
let req = VNRecognizeTextRequest()
req.recognitionLevel = .accurate
req.recognitionLanguages = CommandLine.arguments.count > 2
    ? CommandLine.arguments[2].split(separator: ",").map(String.init) : ["vi-VN", "en-US"]
req.usesLanguageCorrection = false
try VNImageRequestHandler(cgImage: cg).perform([req])
let W = Double(cg.width), H = Double(cg.height)
for obs in (req.results ?? []) {
    guard let t = obs.topCandidates(1).first else { continue }
    let b = obs.boundingBox
    print("\(Int((1 - b.maxY) * H))\t\(Int(b.minX * W))\t\(Int(b.width * W))\t\(Int(b.height * H))\t\(t.string)")
}
