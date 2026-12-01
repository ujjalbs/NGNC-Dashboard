package com.link3.ngncdashboard

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.security.KeyStore
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

data class UserSession(
    val username: String,
    val name: String,
    val role: String,
    val breakMode: Boolean,
    val activeBreak: ActiveBreak?
)

data class ActiveBreak(
    val id: Int,
    val category: String,
    val startTime: String,
    val elapsedSeconds: Int,
    val elapsedFormatted: String
)

data class TaskItem(
    val id: String,
    val description: String,
    val owner: String,
    val startTime: String,
    val status: String,
    val duration: String
)

data class EngineerDutyItem(
    val username: String,
    val name: String,
    val shiftCode: String,
    val shiftStart: String,
    val shiftEnd: String,
    val state: String,
    val stateLabel: String,
    val activeBreak: ActiveBreak?,
    val activeTasks: List<TaskItem>
)

data class BreakCategoryStat(
    val category: String,
    val count: Int,
    val totalMinutes: Double,
    val totalHours: Double,
    val formatted: String,
    val activeNowCount: Int
)

data class EngineerBreakStat(
    val engineerName: String,
    val totalCount: Int,
    val totalMinutes: Double,
    val totalHours: Double,
    val formatted: String
)

data class DutyStatusSnapshot(
    val date: String,
    val hasRosterToday: Boolean,
    val onDutyCount: Int,
    val availableCount: Int,
    val busyCount: Int,
    val breakCount: Int,
    val engineers: List<EngineerDutyItem>,
    val breakCategoriesToday: List<BreakCategoryStat>,
    val breakTotalCount: Int,
    val breakTotalMinutes: Double,
    val breakTotalHours: Double,
    val breakTotalFormatted: String,
    val breakByEngineerToday: List<EngineerBreakStat>
)

data class BreakActionResult(
    val success: Boolean,
    val breakMode: Boolean,
    val activeBreak: ActiveBreak?,
    val message: String
)

data class WaMessageItem(
    val id: Int,
    val chatTitle: String,
    val senderName: String,
    val senderPhone: String,
    val body: String,
    val ngncDomain: String,
    val categoryLabel: String,
    val extractedIds: List<String>,
    val linkedTaskId: String,
    val createdAt: String,
    val isStaffSender: Boolean = false,
    val ackStatus: String = "unread",
    val ackedBy: String = "",
    val solvedBy: String = ""
)

data class WaFeedSnapshot(
    val bridgeStatus: String,
    val todayInstallation: Int,
    val todayTroubleshoot: Int,
    val todaySat: Int,
    val unreadCount: Int,
    val acknowledgedCount: Int,
    val solvedCount: Int,
    val unlinkedCount: Int,
    val messages: List<WaMessageItem>
)

data class AppVersionInfo(
    val latestVersion: String,
    val versionCode: Int,
    val releaseTitle: String,
    val releaseNotes: String,
    val androidAvailable: Boolean,
    val androidFilename: String,
    val androidSize: Long,
    val androidDownloadUrl: String,
    val githubReleasesUrl: String
)

class UnauthorizedException(message: String) : RuntimeException(message)

class ApiClient(context: Context, initialBaseUrl: String) {
    @Volatile
    var baseUrl: String = initialBaseUrl.trim().trimEnd('/')

    @Volatile
    var authToken: String? = null

    private val jsonMedia = "application/json; charset=utf-8".toMediaType()
    private val client: OkHttpClient = buildHttpClient(context.applicationContext)

    private fun buildHttpClient(appContext: Context): OkHttpClient {
        val builder = OkHttpClient.Builder()
            .addInterceptor { chain ->
                val orig = chain.request()
                val tok = authToken
                val req = if (!tok.isNullOrBlank() && orig.header("Authorization") == null) {
                    orig.newBuilder().header("Authorization", "Bearer $tok").build()
                } else {
                    orig
                }
                val resp = chain.proceed(req)
                if (resp.code == 401 && !orig.url.encodedPath.endsWith("/api/auth/login") && !orig.url.encodedPath.endsWith("/api/auth/logout")) {
                    authToken = null
                    resp.close()
                    throw UnauthorizedException("Session expired. Please sign in again.")
                }
                resp
            }
            .connectTimeout(8, TimeUnit.SECONDS)
            .readTimeout(12, TimeUnit.SECONDS)
            .writeTimeout(12, TimeUnit.SECONDS)

        try {
            val sysTmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            sysTmf.init(null as KeyStore?)
            val systemTm = sysTmf.trustManagers.filterIsInstance<X509TrustManager>().first()

            val cf = CertificateFactory.getInstance("X.509")
            val pinnedCert = appContext.resources.openRawResource(R.raw.server_cert).use {
                cf.generateCertificate(it) as X509Certificate
            }
            val pinKs = KeyStore.getInstance(KeyStore.getDefaultType()).apply {
                load(null, null)
                setCertificateEntry("ngnc_server", pinnedCert)
            }
            val pinTmf = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            pinTmf.init(pinKs)
            val pinnedTm = pinTmf.trustManagers.filterIsInstance<X509TrustManager>().first()

            val compositeTm = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    systemTm.checkClientTrusted(chain, authType)
                }

                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    try {
                        systemTm.checkServerTrusted(chain, authType)
                    } catch (sysEx: Exception) {
                        pinnedTm.checkServerTrusted(chain, authType)
                    }
                }

                override fun getAcceptedIssuers(): Array<X509Certificate> =
                    systemTm.acceptedIssuers + pinnedTm.acceptedIssuers
            }
            val sslCtx = SSLContext.getInstance("TLS")
            sslCtx.init(null, arrayOf(compositeTm), null)
            builder.sslSocketFactory(sslCtx.socketFactory, compositeTm)
        } catch (_: Exception) {
        }

        return builder.build()
    }

    private fun url(path: String): String = "${baseUrl.trim().trimEnd('/')}$path"

    private fun parseActiveBreak(obj: JSONObject?): ActiveBreak? {
        if (obj == null) return null
        return ActiveBreak(
            id = obj.optInt("id", 0),
            category = obj.optString("category", "Break"),
            startTime = obj.optString("start_time", ""),
            elapsedSeconds = obj.optInt("elapsed_seconds", 0),
            elapsedFormatted = obj.optString("elapsed_formatted", "0s")
        )
    }

    suspend fun login(username: String, password: String): UserSession = withContext(Dispatchers.IO) {
        val body = JSONObject().apply {
            put("username", username.trim())
            put("password", password)
        }.toString().toRequestBody(jsonMedia)

        val req = Request.Builder().url(url("/api/auth/login")).post(body).build()
        client.newCall(req).execute().use { resp ->
            val raw = resp.body?.string() ?: "{}"
            val json = JSONObject(raw)
            if (!resp.isSuccessful || !json.optBoolean("success", false)) {
                throw RuntimeException(json.optString("message", "Login failed (${resp.code})"))
            }
            authToken = json.optString("token", "").ifBlank { null }
            val u = json.getJSONObject("user")
            UserSession(
                username = u.getString("username"),
                name = u.getString("name"),
                role = u.optString("role", "user"),
                breakMode = u.optBoolean("break_mode", false),
                activeBreak = parseActiveBreak(u.optJSONObject("active_break"))
            )
        }
    }

    suspend fun logout(username: String) = withContext(Dispatchers.IO) {
        try {
            val body = JSONObject().put("username", username).toString().toRequestBody(jsonMedia)
            val req = Request.Builder().url(url("/api/auth/logout")).post(body).build()
            client.newCall(req).execute().close()
        } catch (_: Exception) {
        } finally {
            authToken = null
        }
    }

    suspend fun heartbeat(username: String): ActiveBreak? = withContext(Dispatchers.IO) {
        val body = JSONObject().put("username", username).toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/heartbeat")).post(body).build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string() ?: "{}")
            parseActiveBreak(json.optJSONObject("active_break"))
        }
    }

    suspend fun getDutyStatus(username: String): DutyStatusSnapshot = withContext(Dispatchers.IO) {
        val enc = URLEncoder.encode(username, "UTF-8")
        val req = Request.Builder().url(url("/api/duty-status?username=$enc")).get().build()
        client.newCall(req).execute().use { resp ->
            val raw = resp.body?.string() ?: "{}"
            if (!resp.isSuccessful) {
                throw RuntimeException("Status error (${resp.code})")
            }
            val json = JSONObject(raw)
            val sum = json.getJSONObject("summary")

            val engs = mutableListOf<EngineerDutyItem>()
            val engArr = json.optJSONArray("engineers") ?: JSONArray()
            for (i in 0 until engArr.length()) {
                val e = engArr.getJSONObject(i)
                val tasks = mutableListOf<TaskItem>()
                val tArr = e.optJSONArray("active_tasks") ?: JSONArray()
                for (j in 0 until tArr.length()) {
                    val t = tArr.getJSONObject(j)
                    tasks.add(
                        TaskItem(
                            id = t.optString("id", ""),
                            description = t.optString("description", ""),
                            owner = e.optString("name", ""),
                            startTime = t.optString("start_time", ""),
                            status = "In Progress",
                            duration = t.optString("elapsed_formatted", "")
                        )
                    )
                }
                engs.add(
                    EngineerDutyItem(
                        username = e.optString("username", ""),
                        name = e.optString("name", ""),
                        shiftCode = e.optString("shift_code", ""),
                        shiftStart = e.optString("shift_start", ""),
                        shiftEnd = e.optString("shift_end", ""),
                        state = e.optString("state", "offline"),
                        stateLabel = e.optString("state_label", "Offline"),
                        activeBreak = parseActiveBreak(e.optJSONObject("active_break")),
                        activeTasks = tasks
                    )
                )
            }

            val cats = mutableListOf<BreakCategoryStat>()
            val catArr = json.optJSONArray("break_categories_today") ?: JSONArray()
            for (i in 0 until catArr.length()) {
                val c = catArr.getJSONObject(i)
                cats.add(
                    BreakCategoryStat(
                        category = c.optString("category", ""),
                        count = c.optInt("count", 0),
                        totalMinutes = c.optDouble("total_minutes", 0.0),
                        totalHours = c.optDouble("total_hours", 0.0),
                        formatted = c.optString("formatted", "0s"),
                        activeNowCount = c.optInt("active_now_count", 0)
                    )
                )
            }

            val byEng = mutableListOf<EngineerBreakStat>()
            val byArr = json.optJSONArray("break_by_engineer_today") ?: JSONArray()
            for (i in 0 until byArr.length()) {
                val b = byArr.getJSONObject(i)
                byEng.add(
                    EngineerBreakStat(
                        engineerName = b.optString("engineer_name", ""),
                        totalCount = b.optInt("total_count", 0),
                        totalMinutes = b.optDouble("total_minutes", 0.0),
                        totalHours = b.optDouble("total_hours", 0.0),
                        formatted = b.optString("formatted", "0s")
                    )
                )
            }

            val totals = json.optJSONObject("break_totals_today") ?: JSONObject()
            DutyStatusSnapshot(
                date = json.optString("date", ""),
                hasRosterToday = json.optBoolean("has_roster_today", false),
                onDutyCount = sum.optInt("on_duty_count", 0),
                availableCount = sum.optInt("available_count", 0),
                busyCount = sum.optInt("busy_count", 0),
                breakCount = sum.optInt("break_count", 0),
                engineers = engs,
                breakCategoriesToday = cats,
                breakTotalCount = totals.optInt("total_count", 0),
                breakTotalMinutes = totals.optDouble("total_minutes", 0.0),
                breakTotalHours = totals.optDouble("total_hours", 0.0),
                breakTotalFormatted = totals.optString("formatted", "0s"),
                breakByEngineerToday = byEng
            )
        }
    }

    suspend fun getMyActiveTasks(ownerName: String): List<TaskItem> = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(url("/api/tasks")).get().build()
        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) return@withContext emptyList()
            val arr = JSONArray(resp.body?.string() ?: "[]")
            val out = mutableListOf<TaskItem>()
            val low = ownerName.trim().lowercase()
            for (i in 0 until arr.length()) {
                val t = arr.getJSONObject(i)
                if (t.optString("status") == "In Progress" &&
                    t.optString("owner", "").trim().lowercase() == low
                ) {
                    out.add(
                        TaskItem(
                            id = t.optString("id", ""),
                            description = t.optString("description", ""),
                            owner = t.optString("owner", ""),
                            startTime = t.optString("start_time", ""),
                            status = t.optString("status", ""),
                            duration = t.optString("duration", "")
                        )
                    )
                }
            }
            out
        }
    }

    suspend fun createTask(description: String, owner: String, status: String): TaskItem =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().apply {
                put("description", description)
                put("owner", owner)
                put("status", status)
                if (status == "Pending") put("pending_reason", "Pending dependency")
            }.toString().toRequestBody(jsonMedia)
            val req = Request.Builder().url(url("/api/tasks")).post(payload).build()
            client.newCall(req).execute().use { resp ->
                val json = JSONObject(resp.body?.string() ?: "{}")
                if (!resp.isSuccessful) {
                    throw RuntimeException(json.optString("message", "Task creation failed"))
                }
                TaskItem(
                    id = json.optString("id", ""),
                    description = json.optString("description", ""),
                    owner = json.optString("owner", ""),
                    startTime = json.optString("start_time", ""),
                    status = json.optString("status", status),
                    duration = json.optString("duration", "")
                )
            }
        }

    suspend fun completeTask(taskId: String): TaskItem = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("status", "Completed").toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/tasks/$taskId")).put(payload).build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string() ?: "{}")
            if (!resp.isSuccessful) {
                throw RuntimeException(json.optString("message", "Failed to finish task"))
            }
            TaskItem(
                id = json.optString("id", taskId),
                description = json.optString("description", ""),
                owner = json.optString("owner", ""),
                startTime = json.optString("start_time", ""),
                status = json.optString("status", "Completed"),
                duration = json.optString("duration", "")
            )
        }
    }

    suspend fun quickFinish(username: String, ownerName: String): String = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("username", username)
            put("owner", ownerName)
        }.toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/tasks/quick-finish")).post(payload).build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string() ?: "{}")
            if (resp.code == 409) {
                throw RuntimeException("Multiple active tasks running — tap Finish on the task below.")
            }
            if (!resp.isSuccessful) {
                throw RuntimeException(json.optString("message", "No active task to finish."))
            }
            val t = json.getJSONObject("task")
            "Finished ${t.optString("id")} (${t.optString("duration", "-")})"
        }
    }

    suspend fun startBreak(username: String, engineerName: String, category: String): BreakActionResult =
        withContext(Dispatchers.IO) {
            val payload = JSONObject().apply {
                put("username", username)
                put("engineer_name", engineerName)
                put("category", category)
                put("source", "android")
            }.toString().toRequestBody(jsonMedia)
            val req = Request.Builder().url(url("/api/breaks/start")).post(payload).build()
            client.newCall(req).execute().use { resp ->
                val json = JSONObject(resp.body?.string() ?: "{}")
                if (!resp.isSuccessful || !json.optBoolean("success", false)) {
                    throw RuntimeException(json.optString("message", "Failed to start break"))
                }
                BreakActionResult(
                    success = true,
                    breakMode = true,
                    activeBreak = parseActiveBreak(json.optJSONObject("active_break")),
                    message = json.optString("message", "Break Mode started")
                )
            }
        }

    suspend fun endBreakBack(username: String): BreakActionResult = withContext(Dispatchers.IO) {
        val payload = JSONObject().put("username", username).toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/breaks/back")).post(payload).build()
        client.newCall(req).execute().use { resp ->
            val json = JSONObject(resp.body?.string() ?: "{}")
            if (!resp.isSuccessful || !json.optBoolean("success", false)) {
                throw RuntimeException(json.optString("message", "Failed to return online"))
            }
            BreakActionResult(
                success = true,
                breakMode = false,
                activeBreak = null,
                message = json.optString("message", "Back Online")
            )
        }
    }

    suspend fun getWhatsappFeed(domain: String = "relevant"): WaFeedSnapshot = withContext(Dispatchers.IO) {
        val statusReq = Request.Builder().url(url("/api/whatsapp/status")).get().build()
        var bStatus = "disconnected"
        client.newCall(statusReq).execute().use { r ->
            if (r.isSuccessful) {
                val j = JSONObject(r.body?.string() ?: "{}")
                bStatus = j.optJSONObject("bridge")?.optString("status", "disconnected") ?: "disconnected"
            }
        }
        val taggedParam = if (domain == "all") "0" else "1"
        val msgReq = Request.Builder().url(url("/api/whatsapp/messages?domain=${URLEncoder.encode(domain, "UTF-8")}&tagged_only=$taggedParam&only_outside=1&limit=60")).get().build()
        client.newCall(msgReq).execute().use { r ->
            if (!r.isSuccessful) throw RuntimeException("WhatsApp feed error (${r.code})")
            val j = JSONObject(r.body?.string() ?: "{}")
            val st = j.optJSONObject("stats") ?: JSONObject()
            val arr = j.optJSONArray("messages") ?: JSONArray()
            val items = mutableListOf<WaMessageItem>()
            for (i in 0 until arr.length()) {
                val m = arr.getJSONObject(i)
                val idsArr = m.optJSONArray("extracted_ids") ?: JSONArray()
                val ids = mutableListOf<String>()
                for (k in 0 until idsArr.length()) ids.add(idsArr.optString(k))
                items.add(
                    WaMessageItem(
                        id = m.optInt("id"),
                        chatTitle = m.optString("chat_title", ""),
                        senderName = m.optString("sender_name", ""),
                        senderPhone = m.optString("sender_phone", ""),
                        body = m.optString("body", ""),
                        ngncDomain = m.optString("ngnc_domain", "general"),
                        categoryLabel = m.optString("category_label", ""),
                        extractedIds = ids,
                        linkedTaskId = m.optString("linked_task_id", ""),
                        createdAt = m.optString("created_at", ""),
                        isStaffSender = m.optInt("is_staff_sender", 0) == 1,
                        ackStatus = m.optString("ack_status", "unread"),
                        ackedBy = m.optString("acked_by", ""),
                        solvedBy = m.optString("solved_by", "")
                    )
                )
            }
            WaFeedSnapshot(
                bridgeStatus = bStatus,
                todayInstallation = st.optInt("unread_installation", st.optInt("today_installation", 0)),
                todayTroubleshoot = st.optInt("unread_troubleshoot", st.optInt("today_troubleshoot", 0)),
                todaySat = st.optInt("unread_sat", st.optInt("today_sat", 0)),
                unreadCount = st.optInt("unread_count", 0),
                acknowledgedCount = st.optInt("acknowledged_count", 0),
                solvedCount = st.optInt("solved_count", 0),
                unlinkedCount = st.optInt("unlinked_actionable", 0),
                messages = items
            )
        }
    }

    suspend fun setWhatsappAckStatus(msgId: Int, status: String): String = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("status", status)
        }.toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/whatsapp/messages/$msgId/ack")).post(payload).build()
        client.newCall(req).execute().use { r ->
            val j = JSONObject(r.body?.string() ?: "{}")
            if (!r.isSuccessful) throw RuntimeException(j.optString("message", "Failed (${r.code})"))
            "Marked WA #$msgId as ${status.uppercase()}"
        }
    }

    suspend fun getAppVersion(): AppVersionInfo = withContext(Dispatchers.IO) {
        val req = Request.Builder().url(url("/api/app/version")).get().build()
        client.newCall(req).execute().use { r ->
            val j = JSONObject(r.body?.string() ?: "{}")
            if (!r.isSuccessful || !j.optBoolean("ok", false)) {
                throw RuntimeException(j.optString("message", "Version check failed (${r.code})"))
            }
            AppVersionInfo(
                latestVersion = j.optString("android_version", j.optString("latest_version", "")).removePrefix("v").trim(),
                versionCode = j.optInt("version_code", 0),
                releaseTitle = j.optString("release_title", ""),
                releaseNotes = j.optString("release_notes", ""),
                androidAvailable = j.optBoolean("android_available", false),
                androidFilename = j.optString("android_filename", "NGNC-Dashboard-Android.apk"),
                androidSize = j.optLong("android_size", 0L),
                androidDownloadUrl = j.optString("android_download_url", "/api/app/download/android"),
                githubReleasesUrl = j.optString("github_releases_url", "https://github.com/ujjalbs/NGNC-Dashboard/releases")
            )
        }
    }

    suspend fun downloadAndroidUpdateApk(
        destFile: java.io.File,
        downloadPath: String = "/api/app/download/android",
        onProgress: (Int) -> Unit
    ): java.io.File = withContext(Dispatchers.IO) {
        val fullUrl = if (downloadPath.startsWith("http")) downloadPath else url(downloadPath)
        val req = Request.Builder().url(fullUrl).get().build()
        destFile.parentFile?.mkdirs()
        val tmpFile = java.io.File(destFile.parentFile, "${destFile.name}.part")
        client.newCall(req).execute().use { r ->
            if (!r.isSuccessful) throw RuntimeException("APK download failed (${r.code})")
            val body = r.body ?: throw RuntimeException("Empty APK response")
            val total = body.contentLength()
            var readTotal = 0L
            var lastPct = -1
            body.byteStream().use { input ->
                tmpFile.outputStream().use { output ->
                    val buf = ByteArray(16384)
                    while (true) {
                        val n = input.read(buf)
                        if (n <= 0) break
                        output.write(buf, 0, n)
                        readTotal += n
                        if (total > 0) {
                            val pct = ((readTotal * 100L) / total).toInt().coerceIn(0, 100)
                            if (pct != lastPct) {
                                lastPct = pct
                                withContext(Dispatchers.Main) { onProgress(pct) }
                            }
                        }
                    }
                }
            }
        }
        if (destFile.exists()) destFile.delete()
        if (!tmpFile.renameTo(destFile)) {
            tmpFile.copyTo(destFile, overwrite = true)
            tmpFile.delete()
        }
        destFile
    }

    suspend fun createTaskFromWhatsapp(msgId: Int, ownerName: String): String = withContext(Dispatchers.IO) {
        val payload = JSONObject().apply {
            put("owner", ownerName)
            put("status", "In Progress")
        }.toString().toRequestBody(jsonMedia)
        val req = Request.Builder().url(url("/api/whatsapp/messages/$msgId/create-task")).post(payload).build()
        client.newCall(req).execute().use { r ->
            val j = JSONObject(r.body?.string() ?: "{}")
            if (!r.isSuccessful || !j.optBoolean("ok", false)) {
                throw RuntimeException(j.optString("message", "Failed to create task"))
            }
            val tid = j.optJSONObject("task")?.optString("id") ?: j.optString("task_id", "")
            "Created $tid from WhatsApp #$msgId"
        }
    }
}
