import AVFoundation
import SwiftUI

/// Reads the code on the computer's screen. Only CafresoHQ codes are passed on.
struct ScanScreen: View {
    let found: (URL) -> Void
    @Environment(\.dismiss) private var dismiss
    @State private var allowed: Bool?

    var body: some View {
        NavigationStack {
            Group {
                switch allowed {
                case true?:
                    Camera(found: found).ignoresSafeArea(edges: .bottom)
                        .overlay(alignment: .bottom) {
                            Text("Point at the code on your computer").font(.subheadline.weight(.semibold))
                                .foregroundStyle(Theme.ink).padding(14).card().padding(24)
                        }
                case false?:
                    VStack(spacing: 0) {
                        Blank(icon: "camera", title: "The camera isn't available",
                              text: "Allow the camera for CafresoHQ in the Settings app, or type the office's address instead.")
                        Button("Open Settings") {
                            if let url = URL(string: UIApplication.openSettingsURLString) { UIApplication.shared.open(url) }
                        }
                        .buttonStyle(PixelButton())
                    }
                case nil: ProgressView()
                }
            }
            .page()
            .navigationTitle("Scan the code")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar { ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } } }
        }
        .task {
            let granted = await AVCaptureDevice.requestAccess(for: .video)
            allowed = granted && AVCaptureDevice.default(for: .video) != nil
        }
    }
}

private struct Camera: UIViewRepresentable {
    let found: (URL) -> Void

    func makeCoordinator() -> Reader { Reader(found: found) }

    func makeUIView(context: Context) -> Preview {
        let view = Preview()
        context.coordinator.start(in: view)
        return view
    }

    func updateUIView(_ view: Preview, context: Context) {}

    static func dismantleUIView(_ view: Preview, coordinator: Reader) { coordinator.stop() }

    final class Preview: UIView {
        override class var layerClass: AnyClass { AVCaptureVideoPreviewLayer.self }
        var video: AVCaptureVideoPreviewLayer { layer as! AVCaptureVideoPreviewLayer }
    }

    final class Reader: NSObject, AVCaptureMetadataOutputObjectsDelegate {
        private let session = AVCaptureSession()
        private let queue = DispatchQueue(label: "com.cafreso.hq.camera")
        private let found: (URL) -> Void
        private var done = false

        init(found: @escaping (URL) -> Void) { self.found = found }

        func start(in view: Preview) {
            guard let device = AVCaptureDevice.default(for: .video), let input = try? AVCaptureDeviceInput(device: device),
                  session.canAddInput(input) else { return }
            session.addInput(input)
            let output = AVCaptureMetadataOutput()
            guard session.canAddOutput(output) else { return }
            session.addOutput(output)
            output.setMetadataObjectsDelegate(self, queue: .main)
            output.metadataObjectTypes = [.qr]
            view.video.session = session
            view.video.videoGravity = .resizeAspectFill
            queue.async { [session] in session.startRunning() }
        }

        func stop() { queue.async { [session] in session.stopRunning() } }

        func metadataOutput(_ output: AVCaptureMetadataOutput, didOutput objects: [AVMetadataObject], from connection: AVCaptureConnection) {
            guard !done, let text = (objects.first as? AVMetadataMachineReadableCodeObject)?.stringValue,
                  let url = URL(string: text), url.scheme?.lowercased() == "cafresohq" else { return }
            done = true
            found(url)
        }
    }
}
