<script setup lang="ts">
import { computed } from "vue";
import type { DuplicateType, LockInfo } from "../types";

type Props = {
	show: boolean;
	lockInfo?: LockInfo | null;
	checking?: boolean;
	checkNote?: string | null;
};

const props = withDefaults(defineProps<Props>(), {
	show: false,
	lockInfo: null,
	checking: false,
	checkNote: null,
});

const emit = defineEmits<{ (e: "check-status"): void }>();

const duplicateTypeLabel = computed(() => {
	const t: DuplicateType | undefined = props.lockInfo?.duplicate_type;
	if (t === "Consecutive") return "Arka Arkaya Okutma";
	if (t === "Historical") return "Geçmiş Kayıt Tekrarı";
	if (t === "Legacy") return "Eski Kilit";
	return null;
});

const duplicateTypeClass = computed(() => {
	const t: DuplicateType | undefined = props.lockInfo?.duplicate_type;
	if (t === "Consecutive") return "is-consecutive";
	if (t === "Historical") return "is-historical";
	if (t === "Legacy") return "is-legacy";
	return "";
});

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
</script>

<template>
	<div
		id="qrLock"
		class="qr-lock"
		role="dialog"
		aria-modal="true"
		aria-labelledby="qrLockTitle"
		:class="{ show: show }"
	>
		<div class="qr-lock-inner">
			<div id="qrLockTitle" class="qr-lock-title">ERİŞİM KİLİTLENDİ</div>
			<div id="qrLockDesc" class="qr-lock-desc">
				Mükerrer barkod okutulduğu için tarama durduruldu.
			</div>

			<div v-if="lockInfo" class="qr-lock-details">
				<div v-if="duplicateTypeLabel" class="qr-lock-badge-row">
					<span class="qr-lock-badge" :class="duplicateTypeClass">
						Tekrar Tipi: {{ duplicateTypeLabel }}
					</span>
				</div>
				<div class="qr-lock-row">
					<span class="qr-lock-label">Barkod:</span>
					<span class="qr-lock-value mono">{{ lockInfo.duplicate_qr_code || "—" }}</span>
				</div>
				<div class="qr-lock-row">
					<span class="qr-lock-label">Kilitlenme:</span>
					<span class="qr-lock-value">{{ formatDateTime(lockInfo.locked_at) }}</span>
				</div>
			</div>

			<div class="qr-lock-notice">Kilidin kaldırılması için yetkilinize bildirin.</div>

			<div class="qr-lock-actions">
				<button
					id="qrLockCheckBtn"
					type="button"
					class="qr-lock-btn"
					:disabled="checking"
					:aria-busy="checking ? 'true' : 'false'"
					@click="emit('check-status')"
				>
					{{ checking ? "Kontrol Ediliyor..." : "Durumu Kontrol Et" }}
				</button>
			</div>

			<div
				v-if="checkNote"
				id="qrLockCheckNote"
				class="qr-lock-note"
				role="status"
				aria-live="polite"
			>
				Son kontrol: {{ checkNote }}
			</div>
		</div>
	</div>
</template>

<style scoped>
.qr-lock {
	position: fixed;
	inset: 0;
	background: #dc3545;
	z-index: 10000;
	display: none;
	color: #fff;
}
.qr-lock.show {
	display: flex;
}
.qr-lock-inner {
	margin: auto;
	width: min(560px, 90vw);
	background: rgba(0, 0, 0, 0.2);
	border-radius: 14px;
	padding: 24px;
	box-shadow: 0 12px 40px #000000;
	backdrop-filter: blur(2px);
}
.qr-lock-title {
	font-size: 1.25rem;
	font-weight: 700;
	letter-spacing: 0.03em;
	margin-bottom: 6px;
}
.qr-lock-desc {
	opacity: 0.92;
	margin-bottom: 16px;
}
.qr-lock-details {
	background: rgba(0, 0, 0, 0.22);
	border: 1px solid rgba(255, 255, 255, 0.16);
	border-radius: 10px;
	padding: 12px 14px;
	margin-bottom: 16px;
}
.qr-lock-badge-row {
	margin-bottom: 10px;
}
.qr-lock-badge {
	display: inline-block;
	padding: 4px 10px;
	border-radius: 999px;
	font-size: 0.82rem;
	font-weight: 700;
	background: rgba(255, 255, 255, 0.18);
	color: #fff;
}
.qr-lock-badge.is-consecutive {
	background: #f59e0b;
	color: #111827;
}
.qr-lock-badge.is-historical {
	background: #7f1d1d;
	color: #fef2f2;
	border: 1px solid rgba(255, 255, 255, 0.28);
}
.qr-lock-badge.is-legacy {
	background: rgba(255, 255, 255, 0.22);
	color: #fff;
}
.qr-lock-row {
	display: flex;
	gap: 8px;
	font-size: 0.94rem;
	line-height: 1.45;
}
.qr-lock-row + .qr-lock-row {
	margin-top: 6px;
}
.qr-lock-label {
	min-width: 96px;
	opacity: 0.82;
	font-weight: 600;
}
.qr-lock-value {
	flex: 1;
	font-weight: 600;
	word-break: break-all;
}
.qr-lock-value.mono {
	font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}
.qr-lock-notice {
	font-weight: 600;
	margin-bottom: 16px;
}
.qr-lock-actions {
	display: flex;
}
.qr-lock-btn {
	padding: 12px 18px;
	border-radius: 10px;
	border: none;
	cursor: pointer;
	font-weight: 700;
	background: #ffffff;
	color: #991b1b;
	transition: opacity 0.15s ease;
}
.qr-lock-btn:hover:not(:disabled) {
	opacity: 0.92;
}
.qr-lock-btn:disabled {
	opacity: 0.68;
	cursor: not-allowed;
}
.qr-lock-note {
	margin-top: 12px;
	font-size: 0.9rem;
	font-weight: 500;
	opacity: 0.95;
}

@media (max-width: 420px) {
	.qr-lock-row {
		flex-direction: column;
		gap: 2px;
	}
	.qr-lock-label {
		min-width: 0;
	}
	.qr-lock-btn {
		width: 100%;
	}
}
</style>
