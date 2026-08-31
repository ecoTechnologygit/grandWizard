import CoreTransferable
import PhotosUI
import SwiftUI
import UIKit
import UniformTypeIdentifiers

@main
struct GrandWizardApp: App {
    @StateObject private var settings = OwnerSettings()

    var body: some Scene {
        WindowGroup {
            OwnerHomeView(settings: settings)
                .onOpenURL { url in
                    try? settings.importPass(url.absoluteString)
                }
        }
    }
}

struct OwnerHomeView: View {
    @ObservedObject var settings: OwnerSettings
    @StateObject private var viewModel: OwnerWorkflowViewModel
    @State private var passText = ""
    @State private var showingFiles = false
    @State private var pickerItem: PhotosPickerItem?

    init(settings: OwnerSettings) {
        self.settings = settings
        _viewModel = StateObject(wrappedValue: OwnerWorkflowViewModel(settings: settings))
    }

    var body: some View {
        NavigationStack {
            Form {
                settingsSection
                videoSection
                workflowSection
                resultSection
            }
            .navigationTitle("Grand Wizard")
            .fileImporter(
                isPresented: $showingFiles,
                allowedContentTypes: [.movie, .mpeg4Movie, .quickTimeMovie, .video],
                allowsMultipleSelection: false
            ) { result in
                switch result {
                case .success(let urls):
                    Task { await viewModel.loadVideo(url: urls.first) }
                case .failure:
                    viewModelError(.init(stage: .metadata, message: "Selected video could not be opened."))
                }
            }
            .onChange(of: pickerItem) { _, newValue in
                guard let newValue else { return }
                Task {
                    do {
                        let picked = try await newValue.loadTransferable(type: PickedMovie.self)
                        await viewModel.loadVideo(url: picked?.url)
                    } catch {
                        viewModelError(.init(stage: .metadata, message: "Selected Photos video could not be opened."))
                    }
                }
            }
        }
    }

    private var settingsSection: some View {
        Section("Owner access") {
            TextField("Backend URL", text: Binding(get: { settings.backendURL }, set: { settings.updateBackendURL($0) }))
                .textInputAutocapitalization(.never)
                .keyboardType(.URL)
            TextField("Owner id", text: Binding(get: { settings.ownerID }, set: { settings.updateOwnerID($0) }))
                .textInputAutocapitalization(.never)
            SecureField("Paste access pass", text: $passText)
                .textInputAutocapitalization(.never)
            HStack {
                Button("Import pass") { importPass(passText) }
                Button("Paste clipboard") { importPass(UIPasteboard.general.string ?? "") }
                Button("Clear pass", role: .destructive) { try? settings.clearPass() }
            }
            Label(settings.ownerTokenRestored ? "Owner token saved in Keychain" : "Import the owner access pass before upload", systemImage: settings.ownerTokenRestored ? "lock.fill" : "lock.open")
        }
    }

    private var videoSection: some View {
        Section("Video") {
            HStack {
                Button("Choose from Files") { showingFiles = true }
                PhotosPicker("Choose from Photos", selection: $pickerItem, matching: .videos)
            }
            if let video = viewModel.selectedVideo {
                Text(video.filename)
                Text("\(video.contentType) • \(ByteCountFormatter.string(fromByteCount: video.byteSize, countStyle: .file)) • \(video.durationMilliseconds) ms")
                    .font(.caption)
                    .foregroundStyle(.secondary)
            } else {
                Text("Select one readable local video.")
                    .foregroundStyle(.secondary)
            }
            Button(viewModel.isRunning ? "Uploading…" : "Upload and create clips") {
                Task { await viewModel.run() }
            }
            .disabled(viewModel.isRunning || viewModel.selectedVideo == nil || !settings.ownerTokenRestored)
        }
    }

    private var workflowSection: some View {
        Section("Workflow state") {
            if let jobID = viewModel.currentJobID { Text("Job: \(jobID)").font(.caption.monospaced()) }
            if let state = viewModel.currentState { Text("Current state: \(state)") }
            if let failureReason = viewModel.failureReason { Text("Failure: \(failureReason)").foregroundStyle(.red) }
            ForEach(Array(viewModel.events.enumerated()), id: \.offset) { _, event in
                HStack {
                    Text(event.stage.rawValue)
                    Spacer()
                    Text(event.jobState ?? event.status)
                        .foregroundStyle(event.status == "failed" ? .red : .secondary)
                }
            }
            if let error = viewModel.error {
                Text(error.errorDescription ?? error.message)
                    .foregroundStyle(.red)
            }
        }
    }

    @ViewBuilder
    private var resultSection: some View {
        if let delivery = viewModel.delivery {
            Section("Delivered clips") {
                ForEach(delivery.clipDownloadLinks) { link in
                    Link(link.title, destination: URL(string: link.url)!)
                }
                if delivery.clipDownloadLinks.isEmpty {
                    Text("No downloadable clip links were returned.")
                }
            }
            Section("Transcript and summary") {
                Text(delivery.summary)
                Text(delivery.transcriptText).font(.caption)
                if let url = delivery.fullTextDownloadURL, let link = URL(string: url) {
                    Link("Download transcript", destination: link)
                }
            }
            Section("Captions") {
                ForEach(delivery.captions) { caption in
                    VStack(alignment: .leading, spacing: 4) {
                        Text(caption.platformID).font(.headline)
                        if let headline = caption.headline { Text(headline).font(.subheadline) }
                        Text(caption.caption)
                        if !caption.tags.isEmpty { Text(caption.tags.joined(separator: " ")).foregroundStyle(.secondary) }
                    }
                }
            }
            Section("Original source") {
                if let url = delivery.sourceVideoDownloadURL, let link = URL(string: url) {
                    Link("Open source video", destination: link)
                } else {
                    Text(delivery.sourceVideoUnavailableReason ?? "Original source video access is unavailable.")
                        .foregroundStyle(.secondary)
                }
            }
        }
    }

    private func importPass(_ text: String) {
        do {
            try settings.importPass(text)
            passText = ""
        } catch let error as ClientError {
            viewModelError(error)
        } catch {
            viewModelError(.init(stage: .auth, message: "The owner access pass is invalid."))
        }
    }

    private func viewModelError(_ error: ClientError) {
        // The owner token and signed upload URLs are intentionally not logged or interpolated here.
        viewModel.recordError(error)
    }
}

struct PickedMovie: Transferable {
    let url: URL

    static var transferRepresentation: some TransferRepresentation {
        FileRepresentation(contentType: .movie) { movie in
            SentTransferredFile(movie.url)
        } importing: { received in
            let filename = received.file.lastPathComponent.isEmpty ? UUID().uuidString + ".mov" : received.file.lastPathComponent
            let destination = FileManager.default.temporaryDirectory.appendingPathComponent(filename)
            if FileManager.default.fileExists(atPath: destination.path) {
                try FileManager.default.removeItem(at: destination)
            }
            try FileManager.default.copyItem(at: received.file, to: destination)
            return PickedMovie(url: destination)
        }
    }
}
