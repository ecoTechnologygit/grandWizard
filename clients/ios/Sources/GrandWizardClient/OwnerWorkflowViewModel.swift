import Foundation
import Combine

@MainActor
public final class OwnerWorkflowViewModel: ObservableObject {
    @Published public private(set) var selectedVideo: LocalVideo?
    @Published public private(set) var events: [WorkflowEvent] = []
    @Published public private(set) var currentJobID: String?
    @Published public private(set) var currentState: String?
    @Published public private(set) var failureReason: String?
    @Published public private(set) var delivery: DeliveryPresentation?
    @Published public private(set) var error: ClientError?
    @Published public private(set) var isRunning = false

    private let settings: OwnerSettings
    private let metadataLoader: LocalVideoMetadataLoader
    private let workflow: GrandWizardWorkflow

    public init(
        settings: OwnerSettings,
        metadataLoader: LocalVideoMetadataLoader = LocalVideoMetadataLoader(),
        workflow: GrandWizardWorkflow = GrandWizardWorkflow()
    ) {
        self.settings = settings
        self.metadataLoader = metadataLoader
        self.workflow = workflow
    }

    public func loadVideo(url: URL?) async {
        do {
            selectedVideo = try await metadataLoader.load(url: url)
            self.error = nil
        } catch let clientError as ClientError {
            self.error = clientError
        } catch {
            self.error = ClientError(stage: .metadata, message: "Selected video metadata could not be read.")
        }
    }

    public func run() async {
        guard let selectedVideo else {
            error = ClientError(stage: .metadata, message: "Select a local video before submitting.")
            return
        }
        do {
            isRunning = true
            defer { isRunning = false }
            events.removeAll()
            delivery = nil
            failureReason = nil
            currentJobID = nil
            currentState = nil
            let configuration = try settings.currentConfiguration()
            let result = try await workflow.run(video: selectedVideo, configuration: configuration) { [weak self] event in
                Task { @MainActor in self?.record(event) }
            }
            currentJobID = result.job.job_id
            currentState = result.job.state
            if let deliveryResult = result.deliveryResult {
                delivery = DeliveryPresentation(result: deliveryResult)
            }
            self.error = nil
        } catch let clientError as ClientError {
            self.error = clientError
        } catch {
            self.error = ClientError(stage: .network, message: "The upload workflow failed.")
        }
    }

    public func recordError(_ error: ClientError) {
        self.error = error
    }

    private func record(_ event: WorkflowEvent) {
        events.append(event)
        if let jobID = event.jobID { currentJobID = jobID }
        if let state = event.jobState { currentState = state }
        if let failureReason = event.failureReason { self.failureReason = failureReason }
    }
}
