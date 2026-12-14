<script setup lang="ts">
import { ref, onMounted, onUnmounted } from "vue";

const frappe = (window as any).frappe;

type DuplicateType = "Consecutive" | "Historical" | "Legacy";
type LockStatus = "Locked" | "Unlocked";
type DashboardTab = "active" | "history";

interface LockedUserRecord {
	name: string;
	locked_user: string;
	locked_user_full_name?: string | null;
	status: LockStatus;
	locked_at: string | null;
	duplicate_type: DuplicateType;
	duplicate_qr_code: string | null;
	original_scan_time: string | null;
	original_scanned_by: string | null;
	original_scanned_by_full_name?: string | null;
	device_label?: string | null;
	ip_address?: string | null;
}

interface LockHistoryRecord extends LockedUserRecord {
	unlocked_by?: string | null;
	unlocked_by_full_name?: string | null;
	unlocked_at?: string | null;
}

const activeTab = ref<DashboardTab>("active");
const lockedUsers = ref<LockedUserRecord[]>([]);
const historyRecords = ref<LockHistoryRecord[]>([]);
const isLoading = ref(true);
const isHistoryLoading = ref(false);
const hasLoadedHistory = ref(false);
const lockedError = ref<string | null>(null);
const historyError = ref<string | null>(null);
const isUnlocking = ref<Record<string, boolean>>({});
const pendingConfirmRecord = ref<LockedUserRecord | null>(null);

let pollInterval: ReturnType<typeof setInterval> | null = null;

function formatDateTime(val?: string | null): string {
	if (!val) return "—";
	const match = val.match(/^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})/);
	if (match) {
		const [, year, month, day, hour, minute, second] = match;
		return `${day}.${month}.${year} ${hour}:${minute}:${second}`;
	}
	const parsed = new Date(val);
	if (Number.isNaN(parsed.getTime())) return val;
	const pad = (n: number) => String(n).padStart(2, "0");
	return `${pad(parsed.getDate())}.${pad(parsed.getMonth() + 1)}.${parsed.getFullYear()} ${pad(
		parsed.getHours()
	)}:${pad(parsed.getMinutes())}:${pad(parsed.getSeconds())}`;
}

function getDuplicateLabel(type?: DuplicateType | null): string {
	if (type === "Consecutive") return "Arka Arkaya Okutma";
	if (type === "Historical") return "Geçmiş Kayıt Tekrarı";
	if (type === "Legacy") return "Eski Kilit";
	return type || "Bilinmiyor";
}

function getDuplicateBadgeClass(type?: DuplicateType | null): string {
	if (type === "Consecutive") return "badge-consecutive";
	if (type === "Historical") return "badge-historical";
	return "badge-legacy";
}

function formatOriginalScan(record: LockedUserRecord): string {
	const timeStr = formatDateTime(record.original_scan_time);
	const userStr = record.original_scanned_by_full_name || record.original_scanned_by || "—";
	if (!record.original_scan_time && !record.original_scanned_by && !record.original_scanned_by_full_name) {
		return "—";
	}
	return `${timeStr} — ${userStr}`;
}

function extractErrorMessage(err: any, fallback: string): string {
	const msg = err?.message;
	if (typeof msg === "string" && msg.trim() && msg.trim() !== "Invalid response") {
		return msg.trim();
	}
	return fallback;
}

const fetchLockedUsers = async () => {
	try {
		const res = await frappe.call({
			method: "qr_scanner.api.get_locked_users",
		});
		if (!Array.isArray(res?.message)) {
			throw new Error("Invalid response");
		}
		const rows: LockedUserRecord[] = res.message;
		lockedUsers.value = rows;
		lockedError.value = null;

		if (pendingConfirmRecord.value) {
			const stillActive = rows.find((r) => r.name === pendingConfirmRecord.value?.name);
			if (!stillActive) {
				pendingConfirmRecord.value = null;
			}
		}
	} catch (err) {
		console.error("Failed to fetch locked users", err);
		lockedError.value = extractErrorMessage(
			err,
			"Kilitli kullanıcılar alınamadı. Bağlantınızı veya oturumunuzu kontrol edin."
		);
	} finally {
		isLoading.value = false;
	}
};

const fetchHistory = async () => {
	if (!hasLoadedHistory.value && !historyError.value) {
		isHistoryLoading.value = true;
	}
	try {
		const res = await frappe.call({
			method: "qr_scanner.api.get_lock_history",
			args: { limit: 50 },
		});
		if (!Array.isArray(res?.message)) {
			throw new Error("Invalid response");
		}
		historyRecords.value = res.message;
		hasLoadedHistory.value = true;
		historyError.value = null;
	} catch (err) {
		console.error("Failed to fetch lock history", err);
		historyError.value = extractErrorMessage(
			err,
			"Kilit geçmişi alınamadı. Bağlantınızı veya oturumunuzu kontrol edin."
		);
	} finally {
		isHistoryLoading.value = false;
	}
};

const retryLockedUsers = async () => {
	if (lockedUsers.value.length === 0) {
		isLoading.value = true;
	}
	await fetchLockedUsers();
};

const retryHistory = async () => {
	if (historyRecords.value.length === 0) {
		isHistoryLoading.value = true;
	}
	await fetchHistory();
};

const switchTab = (tab: DashboardTab) => {
	activeTab.value = tab;
	if (tab === "history") {
		fetchHistory();
	} else {
		fetchLockedUsers();
	}
};

const unlockRecord = async (record: LockedUserRecord) => {
	const targetUser = record.locked_user;
	if (!targetUser || isUnlocking.value[targetUser]) return;

	isUnlocking.value[targetUser] = true;
	try {
		const res = await frappe.call({
			method: "qr_scanner.api.remote_unlock",
			args: { target_user: targetUser, lock_name: record.name },
		});

		if (res?.message?.ok) {
			frappe.show_alert({ message: "Kullanıcının kilidi kaldırıldı.", indicator: "green" });
			lockedUsers.value = lockedUsers.value.filter((u) => u.locked_user !== targetUser);
			if (pendingConfirmRecord.value?.locked_user === targetUser) {
				pendingConfirmRecord.value = null;
			}
			await fetchLockedUsers();
			if (hasLoadedHistory.value || activeTab.value === "history") {
				await fetchHistory();
			}
		} else {
			frappe.show_alert({
				message: res?.message?.msg || "Kilit kaldırılamadı.",
				indicator: "red",
			});
			await fetchLockedUsers();
		}
	} catch (err) {
		frappe.show_alert({ message: "Kilit kaldırılırken bir hata oluştu.", indicator: "red" });
	} finally {
		isUnlocking.value[targetUser] = false;
	}
};

const handleUnlockClick = (record: LockedUserRecord) => {
	if (record.duplicate_type === "Historical") {
		pendingConfirmRecord.value = record;
		return;
	}
	unlockRecord(record);
};

const closeConfirmModal = () => {
	if (
		pendingConfirmRecord.value &&
		isUnlocking.value[pendingConfirmRecord.value.locked_user]
	) {
		return;
	}
	pendingConfirmRecord.value = null;
};

const confirmHistoricalUnlock = async () => {
	if (!pendingConfirmRecord.value) return;
	await unlockRecord(pendingConfirmRecord.value);
};

const refreshCurrentView = () => {
	fetchLockedUsers();
	if (activeTab.value === "history") {
		fetchHistory();
	}
};

const LOCK_LOG_DOCTYPE = "QR Scan Lock Log";

const subscribeLockLogRoom = () => {
	if (frappe?.realtime?.socket) {
		frappe.realtime.doctype_subscribe?.(LOCK_LOG_DOCTYPE);
	}
};

const onLockUpdated = () => {
	fetchLockedUsers();
	if (activeTab.value === "history" || hasLoadedHistory.value) {
		fetchHistory();
	}
};

const onKeydown = (ev: KeyboardEvent) => {
	if (ev.key === "Escape" && pendingConfirmRecord.value) {
		closeConfirmModal();
	}
};

onMounted(() => {
	fetchLockedUsers();
	pollInterval = setInterval(refreshCurrentView, 5000);
	if (frappe?.realtime?.socket) {
		subscribeLockLogRoom();
		frappe.realtime.on?.("connect", subscribeLockLogRoom);
		frappe.realtime.on?.("qr_lock_updated", onLockUpdated);
	}
	window.addEventListener("keydown", onKeydown);
});

onUnmounted(() => {
	if (pollInterval) {
		clearInterval(pollInterval);
		pollInterval = null;
	}
	if (frappe?.realtime?.socket) {
		frappe.realtime.doctype_unsubscribe?.(LOCK_LOG_DOCTYPE);
	}
	frappe?.realtime?.off?.("connect", subscribeLockLogRoom);
	frappe?.realtime?.off?.("qr_lock_updated", onLockUpdated);
	window.removeEventListener("keydown", onKeydown);
});
</script>

<template>
	<div class="locked-users-container">
		<div class="dashboard-topbar">
			<div class="tab-bar" role="tablist" aria-label="Kilit Yönetimi Sekmeleri">
				<button
					type="button"
					role="tab"
					class="tab-btn"
					:class="{ active: activeTab === 'active' }"
					:aria-selected="activeTab === 'active'"
					@click="switchTab('active')"
				>
					Aktif Kilitliler ({{ lockedUsers.length }})
				</button>
				<button
					type="button"
					role="tab"
					class="tab-btn"
					:class="{ active: activeTab === 'history' }"
					:aria-selected="activeTab === 'history'"
					@click="switchTab('history')"
				>
					Kilit Geçmişi
				</button>
			</div>

			<a href="/app/qr-scan-lock-log" class="all-records-link">Tüm Kayıtlar ↗</a>
		</div>

		<!-- Active Locks Tab -->
		<div v-if="activeTab === 'active'">
			<div v-if="isLoading" class="loading-state">Kilitli kullanıcılar yükleniyor...</div>

			<div v-else-if="lockedError && lockedUsers.length === 0" class="error-state" role="alert">
				<div class="error-title">Kilitli kullanıcılar yüklenemedi</div>
				<div class="error-subtitle">{{ lockedError }}</div>
				<button type="button" class="btn btn-secondary btn-sm retry-btn" @click="retryLockedUsers">
					Tekrar Dene
				</button>
			</div>

			<div v-else-if="lockedUsers.length === 0" class="empty-state">
				<svg
					width="48"
					height="48"
					viewBox="0 0 24 24"
					fill="none"
					stroke="currentColor"
					stroke-width="1.5"
					stroke-linecap="round"
					stroke-linejoin="round"
					class="empty-icon"
				>
					<rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect>
					<path d="M7 11V7a5 5 0 0 1 10 0v4"></path>
				</svg>
				<div class="empty-title">Harika! Kilitli hiçbir kullanıcı yok.</div>
				<div class="empty-subtitle">Saha operasyonu kesintisiz devam ediyor.</div>
			</div>

			<template v-else>
				<div v-if="lockedError" class="refresh-warning-banner" role="alert">
					<span>Son yenileme başarısız oldu: {{ lockedError }}</span>
					<button type="button" class="btn-link-retry" @click="retryLockedUsers">
						Tekrar Dene
					</button>
				</div>
				<div class="card-list">
				<div v-for="record in lockedUsers" :key="record.name" class="lock-card">
					<div class="card-header-row">
						<div class="user-identity">
							<span class="user-fullname">{{
								record.locked_user_full_name || record.locked_user
							}}</span>
							<span class="user-id">({{ record.locked_user }})</span>
						</div>
						<span class="dup-badge" :class="getDuplicateBadgeClass(record.duplicate_type)">
							● {{ getDuplicateLabel(record.duplicate_type) }}
						</span>
					</div>

					<div class="card-meta-row">
						<span class="meta-item">
							<span class="meta-label">QR:</span>
							<span class="mono">{{ record.duplicate_qr_code || "—" }}</span>
						</span>
						<span class="meta-sep">|</span>
						<span class="meta-item">
							<span class="meta-label">Kilit:</span>
							<span>{{ formatDateTime(record.locked_at) }}</span>
						</span>
					</div>

					<div class="card-footer-row">
						<div class="original-scan-info">
							<span class="meta-label">İlk Okutma:</span>
							<span>{{ formatOriginalScan(record) }}</span>
						</div>

						<button
							type="button"
							class="btn btn-danger btn-sm unlock-btn"
							:disabled="Boolean(isUnlocking[record.locked_user])"
							@click="handleUnlockClick(record)"
						>
							<svg
								v-if="isUnlocking[record.locked_user]"
								width="14"
								height="14"
								viewBox="0 0 24 24"
								fill="none"
								class="spin-anim"
								stroke="currentColor"
								stroke-width="2"
								stroke-linecap="round"
								stroke-linejoin="round"
							>
								<line x1="12" y1="2" x2="12" y2="6"></line>
								<line x1="12" y1="18" x2="12" y2="22"></line>
								<line x1="4.93" y1="4.93" x2="7.76" y2="7.76"></line>
								<line x1="16.24" y1="16.24" x2="19.07" y2="19.07"></line>
								<line x1="2" y1="12" x2="6" y2="12"></line>
								<line x1="18" y1="12" x2="22" y2="12"></line>
								<line x1="4.93" y1="19.07" x2="7.76" y2="16.24"></line>
								<line x1="16.24" y1="4.93" x2="19.07" y2="7.76"></line>
							</svg>
							<svg
								v-else
								width="14"
								height="14"
								viewBox="0 0 24 24"
								fill="none"
								stroke="currentColor"
								stroke-width="2"
								stroke-linecap="round"
								stroke-linejoin="round"
							>
								<rect x="3" y="11" width="18" height="11" rx="2" ry="2"></rect>
								<path d="M7 11V7a5 5 0 0 1 9.9-1"></path>
							</svg>
							{{ isUnlocking[record.locked_user] ? "Açılıyor..." : "Kilidi Kaldır" }}
						</button>
					</div>
				</div>
				</div>
			</template>
		</div>

		<!-- History Tab -->
		<div v-else>
			<div v-if="isHistoryLoading" class="loading-state">Kilit geçmişi yükleniyor...</div>

			<div v-else-if="historyError && historyRecords.length === 0" class="error-state" role="alert">
				<div class="error-title">Kilit geçmişi yüklenemedi</div>
				<div class="error-subtitle">{{ historyError }}</div>
				<button type="button" class="btn btn-secondary btn-sm retry-btn" @click="retryHistory">
					Tekrar Dene
				</button>
			</div>

			<div v-else-if="historyRecords.length === 0" class="empty-state">
				<div class="empty-title">Henüz kilit geçmişi kaydı bulunmuyor.</div>
				<div class="empty-subtitle">Oluşan kilit ve kilit açma işlemleri burada listelenir.</div>
			</div>

			<template v-else>
				<div v-if="historyError" class="refresh-warning-banner" role="alert">
					<span>Son yenileme başarısız oldu: {{ historyError }}</span>
					<button type="button" class="btn-link-retry" @click="retryHistory">
						Tekrar Dene
					</button>
				</div>
				<div class="card-list">
				<div v-for="item in historyRecords" :key="item.name" class="lock-card history-card">
					<div class="card-header-row">
						<div class="user-identity">
							<span class="user-fullname">{{
								item.locked_user_full_name || item.locked_user
							}}</span>
							<span class="user-id">({{ item.locked_user }})</span>
						</div>
						<div class="badge-group">
							<span class="dup-badge" :class="getDuplicateBadgeClass(item.duplicate_type)">
								● {{ getDuplicateLabel(item.duplicate_type) }}
							</span>
							<span
								class="status-badge"
								:class="item.status === 'Locked' ? 'status-locked' : 'status-unlocked'"
							>
								{{ item.status === "Locked" ? "Locked" : "Unlocked" }}
							</span>
						</div>
					</div>

					<div class="card-meta-row">
						<span class="meta-item">
							<span class="meta-label">QR:</span>
							<span class="mono">{{ item.duplicate_qr_code || "—" }}</span>
						</span>
						<span class="meta-sep">|</span>
						<span class="meta-item">
							<span class="meta-label">Kilit:</span>
							<span>{{ formatDateTime(item.locked_at) }}</span>
						</span>
					</div>

					<div class="card-meta-row secondary-meta">
						<span class="meta-item">
							<span class="meta-label">İlk Okutma:</span>
							<span>{{ formatOriginalScan(item) }}</span>
						</span>
					</div>

					<div class="card-meta-row secondary-meta">
						<span class="meta-item">
							<span class="meta-label">Kilidi Açan:</span>
							<span>{{ item.unlocked_by_full_name || item.unlocked_by || "—" }}</span>
						</span>
						<span class="meta-sep">|</span>
						<span class="meta-item">
							<span class="meta-label">Açılma:</span>
							<span>{{ formatDateTime(item.unlocked_at) }}</span>
						</span>
					</div>
				</div>
				</div>
			</template>
		</div>

		<!-- Historical Confirmation Modal -->
		<div
			v-if="pendingConfirmRecord"
			class="modal-backdrop"
			role="dialog"
			aria-modal="true"
			aria-labelledby="unlockConfirmTitle"
			@click.self="closeConfirmModal"
		>
			<div class="confirm-modal">
				<div class="confirm-header">
					<span class="dup-badge badge-historical">● Geçmiş Kayıt Tekrarı</span>
					<h3 id="unlockConfirmTitle" class="confirm-title">Kilidi Kaldırma Onayı</h3>
				</div>

				<p class="confirm-desc">
					Bu barkod daha önce farklı bir zamanda veya başka bir operatör tarafından okutulmuş.
					Kilidi kaldırmadan önce ilk okutma bilgilerini doğrulayın:
				</p>

				<div class="confirm-details">
					<div class="confirm-row">
						<span class="confirm-label">Kullanıcı:</span>
						<span class="confirm-value">
							{{ pendingConfirmRecord.locked_user_full_name || pendingConfirmRecord.locked_user }}
							({{ pendingConfirmRecord.locked_user }})
						</span>
					</div>
					<div class="confirm-row">
						<span class="confirm-label">Barkod (QR):</span>
						<span class="confirm-value mono">{{
							pendingConfirmRecord.duplicate_qr_code || "—"
						}}</span>
					</div>
					<div class="confirm-row">
						<span class="confirm-label">İlk Okutma Zamanı:</span>
						<span class="confirm-value">{{
							formatDateTime(pendingConfirmRecord.original_scan_time)
						}}</span>
					</div>
					<div class="confirm-row">
						<span class="confirm-label">İlk Okutan:</span>
						<span class="confirm-value">{{
							pendingConfirmRecord.original_scanned_by_full_name ||
							pendingConfirmRecord.original_scanned_by ||
							"—"
						}}</span>
					</div>
				</div>

				<div class="confirm-actions">
					<button
						type="button"
						class="btn btn-secondary btn-sm"
						:disabled="Boolean(isUnlocking[pendingConfirmRecord.locked_user])"
						@click="closeConfirmModal"
					>
						Vazgeç
					</button>
					<button
						type="button"
						class="btn btn-danger btn-sm"
						:disabled="Boolean(isUnlocking[pendingConfirmRecord.locked_user])"
						@click="confirmHistoricalUnlock"
					>
						{{
							isUnlocking[pendingConfirmRecord.locked_user]
								? "Açılıyor..."
								: "Onayla ve Kilidi Kaldır"
						}}
					</button>
				</div>
			</div>
		</div>
	</div>
</template>

<style scoped>
.locked-users-container {
	max-width: 880px;
	margin: 0 auto;
	padding: 20px;
}

.dashboard-topbar {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	flex-wrap: wrap;
	padding-bottom: 14px;
	margin-bottom: 18px;
	border-bottom: 1px solid var(--border-color);
}

.tab-bar {
	display: flex;
	gap: 8px;
	flex-wrap: wrap;
}

.tab-btn {
	border: 1px solid var(--border-color);
	background: var(--control-bg);
	color: var(--text-muted);
	border-radius: 8px;
	padding: 8px 14px;
	font-size: 13px;
	font-weight: 600;
	cursor: pointer;
	transition: all 0.15s ease;
}

.tab-btn:hover {
	color: var(--text-color);
	border-color: var(--text-muted);
}

.tab-btn.active {
	background: var(--primary, #2490ef);
	border-color: var(--primary, #2490ef);
	color: #ffffff;
}

.all-records-link {
	font-size: 13px;
	font-weight: 600;
	color: var(--primary, #2490ef);
	text-decoration: none;
	padding: 6px 10px;
	border-radius: 6px;
}

.all-records-link:hover {
	background: var(--control-bg);
	text-decoration: underline;
}

.loading-state {
	text-align: center;
	padding: 40px 20px;
	color: var(--text-muted);
}

.empty-state {
	text-align: center;
	padding: 56px 20px;
	background: var(--control-bg);
	border-radius: 10px;
	border: 1px solid var(--border-color);
}

.empty-icon {
	opacity: 0.4;
	margin-bottom: 12px;
}

.empty-title {
	font-size: 1.08rem;
	color: var(--text-muted);
	font-weight: 600;
}

.empty-subtitle {
	font-size: 0.9rem;
	color: var(--text-light);
	margin-top: 4px;
}

.error-state {
	text-align: center;
	padding: 40px 20px;
	background: #fef2f2;
	border: 1px solid #fecaca;
	border-radius: 10px;
	color: #991b1b;
}

.error-title {
	font-size: 1.05rem;
	font-weight: 700;
}

.error-subtitle {
	font-size: 0.9rem;
	margin-top: 6px;
	color: #7f1d1d;
}

.retry-btn {
	margin-top: 14px;
	font-weight: 600;
}

.refresh-warning-banner {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 10px;
	flex-wrap: wrap;
	padding: 10px 14px;
	margin-bottom: 12px;
	background: #fffbeb;
	border: 1px solid #fde68a;
	border-radius: 8px;
	color: #92400e;
	font-size: 13px;
}

.btn-link-retry {
	background: none;
	border: none;
	padding: 0;
	color: #92400e;
	font-weight: 700;
	text-decoration: underline;
	cursor: pointer;
}

.card-list {
	display: flex;
	flex-direction: column;
	gap: 12px;
}

.lock-card {
	background: var(--card-bg);
	border: 1px solid var(--border-color);
	border-radius: 10px;
	padding: 14px 16px;
	display: flex;
	flex-direction: column;
	gap: 8px;
	transition: border-color 0.15s ease;
}

.lock-card:hover {
	border-color: var(--text-light);
}

.card-header-row {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 10px;
	flex-wrap: wrap;
}

.user-identity {
	display: flex;
	align-items: baseline;
	gap: 6px;
	flex-wrap: wrap;
}

.user-fullname {
	font-weight: 700;
	font-size: 15px;
	color: var(--text-color);
}

.user-id {
	font-size: 12.5px;
	color: var(--text-muted);
}

.badge-group {
	display: flex;
	align-items: center;
	gap: 6px;
	flex-wrap: wrap;
}

.dup-badge {
	display: inline-flex;
	align-items: center;
	gap: 4px;
	padding: 3px 10px;
	border-radius: 999px;
	font-size: 12px;
	font-weight: 700;
}

.badge-consecutive {
	background: #fef3c7;
	color: #92400e;
	border: 1px solid #f59e0b;
}

.badge-historical {
	background: #fee2e2;
	color: #991b1b;
	border: 1px solid #ef4444;
}

.badge-legacy {
	background: #e5e7eb;
	color: #374151;
	border: 1px solid #9ca3af;
}

.status-badge {
	display: inline-flex;
	align-items: center;
	padding: 3px 9px;
	border-radius: 999px;
	font-size: 12px;
	font-weight: 700;
}

.status-locked {
	background: #fee2e2;
	color: #991b1b;
}

.status-unlocked {
	background: #dcfce7;
	color: #166534;
}

.card-meta-row {
	display: flex;
	align-items: center;
	gap: 10px;
	flex-wrap: wrap;
	font-size: 13px;
	color: var(--text-color);
}

.secondary-meta {
	color: var(--text-muted);
	font-size: 12.5px;
}

.meta-item {
	display: inline-flex;
	align-items: center;
	gap: 4px;
	flex-wrap: wrap;
}

.meta-label {
	color: var(--text-muted);
	font-weight: 600;
}

.meta-sep {
	color: var(--text-light);
}

.mono {
	font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
	word-break: break-all;
}

.card-footer-row {
	display: flex;
	align-items: center;
	justify-content: space-between;
	gap: 12px;
	flex-wrap: wrap;
	padding-top: 6px;
	border-top: 1px dashed var(--border-color);
}

.original-scan-info {
	font-size: 13px;
	color: var(--text-color);
	display: flex;
	align-items: center;
	gap: 5px;
	flex-wrap: wrap;
}

.unlock-btn {
	display: inline-flex;
	align-items: center;
	gap: 6px;
	font-weight: 600;
}

.btn-danger {
	background-color: var(--red-500, #dc3545);
	color: #ffffff;
	border: none;
	border-radius: 6px;
	padding: 6px 14px;
	cursor: pointer;
	transition: opacity 0.2s;
}

.btn-danger:hover:not(:disabled) {
	opacity: 0.9;
}

.btn-danger:disabled {
	opacity: 0.6;
	cursor: not-allowed;
}

.btn-secondary {
	background: var(--control-bg);
	color: var(--text-color);
	border: 1px solid var(--border-color);
	border-radius: 6px;
	padding: 6px 14px;
	cursor: pointer;
}

.btn-secondary:disabled {
	opacity: 0.6;
	cursor: not-allowed;
}

.modal-backdrop {
	position: fixed;
	inset: 0;
	background: rgba(15, 23, 42, 0.55);
	z-index: 1050;
	display: flex;
	align-items: center;
	justify-content: center;
	padding: 16px;
}

.confirm-modal {
	width: min(500px, 100%);
	background: var(--card-bg, #ffffff);
	border: 1px solid var(--border-color);
	border-radius: 12px;
	padding: 20px;
	box-shadow: 0 20px 50px rgba(0, 0, 0, 0.25);
	display: flex;
	flex-direction: column;
	gap: 14px;
}

.confirm-header {
	display: flex;
	flex-direction: column;
	align-items: flex-start;
	gap: 8px;
}

.confirm-title {
	margin: 0;
	font-size: 17px;
	font-weight: 700;
	color: var(--text-color);
}

.confirm-desc {
	margin: 0;
	font-size: 13.5px;
	color: var(--text-muted);
	line-height: 1.45;
}

.confirm-details {
	background: var(--control-bg);
	border: 1px solid var(--border-color);
	border-radius: 8px;
	padding: 12px;
	display: flex;
	flex-direction: column;
	gap: 8px;
}

.confirm-row {
	display: flex;
	justify-content: space-between;
	gap: 12px;
	font-size: 13px;
}

.confirm-label {
	color: var(--text-muted);
	font-weight: 600;
	white-space: nowrap;
}

.confirm-value {
	color: var(--text-color);
	font-weight: 600;
	text-align: right;
	word-break: break-word;
}

.confirm-actions {
	display: flex;
	justify-content: flex-end;
	gap: 10px;
	flex-wrap: wrap;
}

.spin-anim {
	animation: spin 1s linear infinite;
}

@keyframes spin {
	100% {
		transform: rotate(360deg);
	}
}

@media (max-width: 420px) {
	.locked-users-container {
		padding: 12px;
	}

	.meta-sep {
		display: none;
	}

	.card-meta-row {
		flex-direction: column;
		align-items: flex-start;
		gap: 4px;
	}

	.card-footer-row {
		flex-direction: column;
		align-items: stretch;
	}

	.unlock-btn {
		width: 100%;
		justify-content: center;
		padding: 10px;
	}

	.confirm-row {
		flex-direction: column;
		gap: 2px;
	}

	.confirm-value {
		text-align: left;
	}

	.confirm-actions {
		flex-direction: column-reverse;
	}

	.confirm-actions .btn {
		width: 100%;
	}
}
</style>
