import SwiftUI
import VoiceStudioKit

struct ModelsView: View {
    @Environment(AppModel.self) private var model
    @Environment(\.vsTheme) private var theme
    @State private var reviewing: PhoneModel?
    var body: some View {
        @Bindable var phone = model.phone
        Form {
            Section {
                Label(model.t("mobile.local.storage_used", ["size": ByteCountFormatter.string(fromByteCount: phone.used, countStyle: .file)]), systemImage: "internaldrive")
                Toggle(model.t("mobile.simple.mobile_data"), isOn: $phone.allowMobileData)
            }.listRowBackground(theme.color("surface"))
            if phone.error != nil {
                Text(model.t("mobile.simple.models_error")).foregroundStyle(theme.color("error"))
                Button(model.t("mobile.simple.retry")) { phone.error = nil; Task { await phone.refresh() } }
            }
            ForEach(phone.models) { item in
                Section {
                    HStack {
                        VStack(alignment: .leading, spacing: 4) {
                            Text(item.name).font(.headline)
                            Text(model.t("mobile.simple." + item.capability.rawValue)).font(.subheadline).foregroundStyle(theme.color("textMuted"))
                        }
                        Spacer()
                        Button(model.t("mobile.local.review_licence"), systemImage: "info.circle") { reviewing = item }.labelStyle(.iconOnly).accessibilityIdentifier("model.licence."+item.id).studioButton(.tertiary)
                    }
                    Text(ByteCountFormatter.string(fromByteCount: item.total_bytes, countStyle: .file)).font(.subheadline).foregroundStyle(theme.color("textMuted"))
                    if !item.fits() { Text(model.t("mobile.local.ram_required", ["ram": String(item.min_ram_gb)])) }
                    if let failure = phone.downloadFailures[item.id] { Text(model.t(failure.key)).foregroundStyle(theme.color("error")) }
                    if let value = phone.progress[item.id] {
                        if let details = phone.downloadDetails[item.id] { ModelDownloadStatus(details: details) }
                        else { ProgressView(value: value).accessibilityLabel(model.t("mobile.local.download")) }
                        HStack {
                            if let stage = phone.downloadDetails[item.id]?.stage,stage == "waiting" || stage == "waiting_metered" {
                                Button(model.t("mobile.downloads.use_connection")) { phone.downloadNow(item) }.studioButton(.tertiary)
                            }
                            Button(model.t("mobile.downloads.pause")) { phone.pause(item) }.studioButton(.tertiary)
                            Button(model.t("common.cancel")) { phone.cancel(item) }.studioButton(.tertiary)
                        }
                    } else if phone.installed.contains(item.id) {
                        Button(model.t("common.delete"), role: .destructive) { Task { await phone.delete(item) } }
                    } else {
                        if phone.paused.contains(item.id) && phone.downloadFailures[item.id] == nil { Text(model.t("mobile.downloads.paused")) }
                        ModelDownloadButton(items: [item], titleKey: phone.paused.contains(item.id) ? "mobile.simple.resume" : "mobile.local.download")
                    }

                }.listRowBackground(theme.color("surface"))
            }
        }.scrollContentBackground(.hidden).background(theme.color("canvas").ignoresSafeArea())
        .navigationTitle(model.t("mobile.local.models")).navigationBarTitleDisplayMode(.large)
        .task { await phone.refresh() }
        .vsSheet(item: $reviewing) { item in
            ModelLicenceSheet(item: item)
        }
    }
}

struct ModelLicenceSheet: View {
    @Environment(AppModel.self) private var model
    @Environment(\.vsTheme) private var theme
    @Environment(\.dismiss) private var dismiss
    let item: PhoneModel
    var onAccepted: () -> Void = {}
    @State private var checked = false
    @State private var saving = false
    private static let rightIcons = ["commercial": "briefcase", "outputs": "waveform", "redistribution": "square.and.arrow.up", "voice": "person.wave.2"]
    private static let categoryIcons = ["commercial-ok": "checkmark.seal", "conditional": "exclamationmark.circle", "non-commercial": "nosign"]
    var body: some View {
        let canAccept = checked && !saving
        let review = item.licence.review
        NavigationStack {
            Form {
                Section {
                    VStack(alignment: .leading, spacing: 6) {
                        Text(item.name).font(.title2.weight(.semibold))
                        Label(model.t("mobile.local.category." + item.licence.category), systemImage: Self.categoryIcons[item.licence.category] ?? "questionmark.circle")
                            .font(.subheadline).foregroundStyle(theme.color(item.licence.category == "commercial-ok" ? "text" : "textMuted"))
                    }
                }.listRowBackground(theme.color("surface"))
                Section {
                    ForEach(review.rights, id: \.key) { right in
                        LabeledContent {
                            Text(model.t("mobile.local.right_" + right.status))
                                .foregroundStyle(theme.color(right.status == "restricted" ? "error" : "textMuted"))
                        } label: { Label(model.t("mobile.local.right_" + right.key), systemImage: Self.rightIcons[right.key] ?? "circle") }
                    }
                }.listRowBackground(theme.color("surface"))
                if review.notes != nil || !item.licence.credit.isEmpty {
                    Section {
                        if let notes = review.notes { Text(notes).font(.subheadline).fixedSize(horizontal: false, vertical: true).textSelection(.enabled) }
                    } footer: { if !item.licence.credit.isEmpty { Text(item.licence.credit).font(.footnote).foregroundStyle(theme.color("textMuted")) } }
                    .listRowBackground(theme.color("surface"))
                }
                if review.evidenceURL != nil || review.sourceURL != nil {
                    Section {
                        if let url = review.evidenceURL { Link(destination: url) { Label(model.t("mobile.local.licence_view"), systemImage: "doc.text") } }
                        if let url = review.sourceURL { Link(destination: url) { Label(model.t("mobile.local.licence_source"), systemImage: "link") } }
                    }.listRowBackground(theme.color("surface"))
                }
                Section {
                    DisclosureGroup(model.t("mobile.local.exact_terms")) {
                        ForEach(item.licence.termLines, id: \.key) { line in
                            VStack(alignment: .leading, spacing: 2) {
                                Text(line.label).font(.caption).foregroundStyle(theme.color("textMuted"))
                                Text(line.value).font(.footnote).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
                            }.accessibilityElement(children: .combine)
                        }
                        Text(model.t("mobile.local.licence_label", ["licence": item.licence.id, "category": item.licence.category])).font(.footnote)
                        if !item.licence.rights_holder.isEmpty && item.licence.rights_holder != item.licence.credit { Text(item.licence.rights_holder).font(.footnote) }
                        Text(model.t("mobile.local.terms_fingerprint", ["fingerprint": item.licence.terms_fingerprint])).font(.footnote.monospaced()).textSelection(.enabled)
                        Text(ListFormatter.localizedString(byJoining: item.languages.map { Locale(identifier: model.l10n.locale).localizedString(forLanguageCode: $0) ?? $0 })).font(.footnote)
                        Text(model.t("mobile.local.storage_used", ["size": ByteCountFormatter.string(fromByteCount: model.phone.modelBytes[item.id] ?? 0, countStyle: .file)])).font(.footnote)
                    }
                }.listRowBackground(theme.color("surface"))
                if model.phone.progress[item.id] == nil && (model.phone.modelBytes[item.id] ?? 0) > 0 && !model.phone.installed.contains(item.id) {
                    Button(model.t("common.delete"), role: .destructive) { Task { await model.phone.delete(item); dismiss() } }
                }
                if item.licence.gated {
                    Section {
                        Toggle(model.t("mobile.local.licence_confirm"), isOn: $checked).accessibilityIdentifier("models.consent").disabled(saving)
                    } footer: { Text(model.t("mobile.local.licensor_notice")) }
                    .listRowBackground(theme.color("surface"))
                    if model.phone.accepted.contains(item.id) {
                        Button(model.t("mobile.local.withdraw"), role: .destructive) {
                            Task { saving = true; defer { saving = false }; if await model.phone.accept(item, accepted: false) { dismiss() } }
                        }
                    }
                }
            }.scrollContentBackground(.hidden)
            .navigationTitle(model.t("mobile.local.review_licence")).navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button(model.t("common.close")) { dismiss() }.disabled(saving)
                }
            }
            .safeAreaInset(edge: .bottom, spacing: 0) {
                if item.licence.gated {
                    Button {
                        Task {
                            saving = true; defer { saving = false }
                            if await model.phone.accept(item, accepted: true) { onAccepted(); dismiss() }
                        }
                    } label: {
                        HStack { if saving { ProgressView() }; Text(model.t("mobile.simple.accept")) }.frame(maxWidth: .infinity, minHeight: 44)
                    }.studioButton(.primary)
                    .disabled(!canAccept).accessibilityIdentifier("models.accept")
                    .padding(Theme.compactInset).background(.bar)
                }
            }
        }.interactiveDismissDisabled(saving)
            .presentationDetents([.large]).presentationDragIndicator(.visible)
    }
}

/// Reused by Models and every compact feature prompt; starting a batch never bypasses terms.
struct ModelDownloadButton: View {
    @Environment(AppModel.self) private var model
    let items: [PhoneModel]
    var titleKey = "mobile.simple.get"
    var prominent = false
    @State private var queue = ModelDownloadQueue([])
    @State private var reviewing: PhoneModel?
    @State private var continueDownloads = false
    private var downloading: Bool { items.contains { model.phone.progress[$0.id] != nil } }
    private var actionKey: String {
        if downloading { return "common.cancel" }
        if items.contains(where: { model.phone.downloadFailures[$0.id] != nil }) { return "mobile.simple.retry" }
        return items.allSatisfy { $0.fits() } ? titleKey : "mobile.local.try_anyway"
    }
    var body: some View {
        Button {
            if downloading {
                queue = ModelDownloadQueue([])
                for item in items { model.phone.cancel(item) }
            } else {
                queue = ModelDownloadQueue(items); advance()
            }
        } label: {
            Text(model.t(actionKey)).frame(maxWidth: prominent ? .infinity : nil)
        }.disabled(items.isEmpty)
            .studioButton(prominent ? .primary : .tertiary)
            .accessibilityIdentifier("models.get")
            .vsSheet(item: $reviewing, onDismiss: {
                if continueDownloads { continueDownloads = false; advance() }
                else { queue = ModelDownloadQueue([]) }
            }) { item in
                ModelLicenceSheet(item: item, onAccepted: { continueDownloads = true }).id(item.id)
            }
    }
    private func advance() {
        while let step = queue.next(installed: model.phone.installed, accepted: model.phone.accepted) {
            switch step {
            case .licence(let item): reviewing = item; return
            case .download(let item): model.phone.download(item)
            }
        }
    }
}

struct RunOnPicker: View {
    @Environment(AppModel.self) private var model
    @Binding var preference: TaskLocation?
    let task: String
    let installed: Bool
    var body: some View {
        if model.connection.client != nil {
            Picker(model.t("mobile.local.run_on"), selection: Binding(get: {
                preference ?? (installed ? .phone : .computer)
            }, set: { value in
                preference = value; model.phone.choose(task, value)
            })) {
                Text(model.t("mobile.local.this_phone")).tag(TaskLocation.phone)
                Text(model.t("mobile.simple.computer")).tag(TaskLocation.computer)
            }.pickerStyle(.segmented).frame(minHeight: 44)
        }

    }
}
struct LocalDownloadPrompt: View {
    @Environment(AppModel.self) private var model
    @Environment(\.vsTheme) private var theme
    let items: [PhoneModel]
    let feature: String
    var compact = false
    var prominent = false
    private var needed: [PhoneModel] { items.filter { !model.phone.ready($0) } }
    private var progress: Double? {
        guard needed.contains(where: { model.phone.progress[$0.id] != nil }) else { return nil }
        let total = needed.reduce(0.0) { $0 + Double($1.total_bytes) }
        return needed.reduce(0.0) { $0 + Double($1.total_bytes) * (model.phone.progress[$1.id] ?? 0) } / max(1, total)
    }
    private var size: String { ByteCountFormatter.string(fromByteCount: needed.reduce(0) { $0 + $1.total_bytes }, countStyle: .file) }
    private var title: String {
        if let item = needed.first, needed.count == 1 {
            return model.t("mobile.simple.download_one", ["name": item.name, "size": size])
        }
        return model.l10n.t("mobile.simple.downloads", ["feature": model.t(feature), "count": String(needed.count), "size": size], count: needed.count)
    }
    var body: some View {
        if !needed.isEmpty {
            Group {
                if compact { summary.padding(.horizontal, Theme.compactInset) }
                else { Card { summary } }
            }.accessibilityElement(children: .contain).accessibilityIdentifier("models.prompt")
        }
    }
    private var summary: some View {
        VStack(alignment: .leading, spacing: VSTokens.spacingGap / 2) {
                HStack(spacing: VSTokens.spacingGap) {
                    NavigationLink { ModelsView() } label: {
                        HStack(spacing: VSTokens.spacingGap) {
                            Image(systemName: "arrow.down.circle").accessibilityHidden(true)
                            VStack(alignment: .leading, spacing: 4) {
                                if let item = needed.first, needed.count == 1 {
                                    Text(item.name).font(.subheadline.weight(.medium))
                                    Text(size).font(.caption).foregroundStyle(theme.color("textMuted"))
                                } else {
                                    Text(title).font(.subheadline.weight(.medium))
                                }
                            }.frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }.studioButton(.tertiary).accessibilityIdentifier("models.open").accessibilityLabel(title)
                    if !prominent { ModelDownloadButton(items: needed, titleKey: "mobile.local.download") }
                }
                if let item = needed.filter({ !$0.fits() }).max(by: { $0.min_ram_gb < $1.min_ram_gb }) {
                    Text(model.t("mobile.local.ram_required", ["ram": String(item.min_ram_gb)])).font(.caption)
                }
                if prominent { ModelDownloadButton(items: needed, titleKey: "mobile.local.download", prominent: true) }
                ForEach(needed) { item in
                    if let failure = model.phone.downloadFailures[item.id] { Text(model.t(failure.key)).font(.caption).foregroundStyle(theme.color("error")) }
                }
                if progress != nil {
                    ForEach(needed) { item in
                        if let details = model.phone.downloadDetails[item.id] {
                            if needed.count > 1 { Text(item.name).font(.caption) }
                            ModelDownloadStatus(details: details)
                            if details.stage == "waiting" || details.stage == "waiting_metered" {
                                Button(model.t("mobile.downloads.use_connection")) { model.phone.downloadNow(item) }.studioButton(.tertiary)
                            }
                        }
                    }
                }
        }
    }
}

struct ModelDownloadStatus: View {
    @Environment(AppModel.self) private var model
    let details: ModelDownloadProgress
    private var state: String {
        switch details.stage {
        case "waiting","waiting_metered","waiting_network","connecting","verifying","paused": return model.t("mobile.downloads."+details.stage)
        case "retrying": return model.t("mobile.downloads.retrying",["seconds": String(details.retrySeconds)])
        default:
            let speed = model.t("mobile.downloads.speed",["speed": ByteCountFormatter.string(fromByteCount: Int64(details.bytesPerSecond),countStyle: .file)])
            let eta: String
            if let seconds = details.etaSeconds,seconds.isFinite,seconds >= 0 {
                let formatter = DateComponentsFormatter(); formatter.allowedUnits = [.hour,.minute,.second]; formatter.unitsStyle = .positional; formatter.zeroFormattingBehavior = .pad
                eta = model.t("mobile.downloads.eta",["time": formatter.string(from: ceil(seconds)) ?? ""])
            } else { eta = model.t("mobile.downloads.estimating") }
            return speed+" · "+eta
        }
    }
    var body: some View {
        VStack(alignment: .leading,spacing: 4) {
            ProgressView(value: details.fraction).accessibilityLabel(model.t("mobile.local.download"))
            Text(details.fraction.formatted(.percent.precision(.fractionLength(0)).locale(Locale(identifier: model.l10n.locale))))
            Text(model.t("mobile.local.transfer",["received": ByteCountFormatter.string(fromByteCount: details.received,countStyle: .file),"total": ByteCountFormatter.string(fromByteCount: details.total,countStyle: .file)]))
            Text(state)
        }.font(.caption).monospacedDigit().fixedSize(horizontal: false,vertical: true)
    }
}
