package com.link3.ngncdashboard

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.FileProvider
import java.io.File
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private val BgDark = Color(0xFF0B0F19)
private val CardDark = Color(0xFF141C2F)
private val BorderDark = Color(0xFF28354F)
private val Emerald = Color(0xFF10B981)
private val SkyBlue = Color(0xFF38BDF8)
private val OrangeBreak = Color(0xFFF97316)
private val RedBusy = Color(0xFFEF4444)
private val YellowOffline = Color(0xFFEAB308)

private val BREAK_BUTTONS = listOf(
    "Break",
    "Lunch Break",
    "Evening Break",
    "Dinner Break",
    "Refreshment Break",
    "Prayer Break"
)

private val TASK_PRESETS = listOf(
    "Ticket Follow-up" to "Ticket follow-up and customer update",
    "Link Down Check" to "Link down troubleshooting and RFO check",
    "OLT / ONU T-Shoot" to "OLT / ONU optical & MAC troubleshooting",
    "BGP / Routing" to "BGP peering / routing verification",
    "Customer Support" to "Customer technical support & call handling",
    "CR Implementation" to "CR / network configuration implementation",
    "Core / Peering" to "Core / aggregation / peering health check",
    "Monitoring" to "NOC real-time link & alarm monitoring",
    "Meeting" to "Team / operational coordination meeting",
    "Shift Handover" to "Shift handover & pending task review"
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContent {
            MaterialTheme(
                colorScheme = darkColorScheme(
                    background = BgDark,
                    surface = CardDark,
                    primary = SkyBlue,
                    secondary = Emerald,
                    onBackground = Color(0xFFF8FAFC),
                    onSurface = Color(0xFFF8FAFC)
                )
            ) {
                Surface(modifier = Modifier.fillMaxSize(), color = BgDark) {
                    NGNCAppRoot()
                }
            }
        }
    }
}

@Composable
fun NGNCAppRoot() {
    val context = LocalContext.current
    val prefs = remember { context.getSharedPreferences("ngnc_prefs", Context.MODE_PRIVATE) }
    val rawSavedServer = remember { prefs.getString("server_url", "https://203.76.96.218:30443") ?: "https://203.76.96.218:30443" }
    val savedServer = remember(rawSavedServer) {
        if (rawSavedServer in listOf("http://203.76.96.218:9000", "https://203.76.96.218:9000", "https://203.76.96.218:9443")) "https://203.76.96.218:30443" else rawSavedServer
    }
    val savedUser = remember { prefs.getString("username", "") ?: "" }

    val api = remember { ApiClient(context, savedServer) }
    var session by remember { mutableStateOf<UserSession?>(null) }

    if (session == null) {
        LoginScreen(
            api = api,
            initialServer = savedServer,
            initialUser = savedUser,
            onLogin = { serverUrl, username, password ->
                api.baseUrl = serverUrl
                val user = api.login(username, password)
                prefs.edit().putString("server_url", serverUrl).putString("username", username).apply()
                session = user
            }
        )
    } else {
        MainDashboardScreen(
            api = api,
            session = session!!,
            onLogout = {
                val uname = session?.username ?: ""
                session = null
                kotlinx.coroutines.CoroutineScope(kotlinx.coroutines.Dispatchers.IO).launch {
                    api.logout(uname)
                }
            }
        )
    }
}

private fun parseSemverParts(ver: String): List<Int> {
    val nums = Regex("\\d+").findAll(ver).mapNotNull { it.value.toIntOrNull() }.take(3).toMutableList()
    while (nums.size < 3) nums.add(0)
    return nums
}

private fun isNewerAppVersion(remoteVer: String, localVer: String): Boolean {
    val r = parseSemverParts(remoteVer)
    val l = parseSemverParts(localVer)
    for (i in 0..2) {
        if (r[i] > l[i]) return true
        if (r[i] < l[i]) return false
    }
    return false
}

private fun launchApkInstaller(context: Context, apkFile: File) {
    val uri: Uri = FileProvider.getUriForFile(context, "${context.packageName}.fileprovider", apkFile)
    val intent = Intent(Intent.ACTION_VIEW).apply {
        setDataAndType(uri, "application/vnd.android.package-archive")
        addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_ACTIVITY_NEW_TASK)
    }
    context.startActivity(intent)
}

@Composable
fun AppUpdateDialog(
    api: ApiClient,
    info: AppVersionInfo,
    onDismiss: () -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    var downloading by remember { mutableStateOf(false) }
    var progressPct by remember { mutableIntStateOf(0) }
    var errorTxt by remember { mutableStateOf<String?>(null) }

    val sizeMb = if (info.androidSize > 0L) String.format(" (%.1f MB)", info.androidSize / (1024.0 * 1024.0)) else ""

    AlertDialog(
        onDismissRequest = { if (!downloading) onDismiss() },
        containerColor = CardDark,
        title = {
            Text(
                "Update Available: v${info.latestVersion}",
                fontWeight = FontWeight.Bold,
                color = Emerald,
                fontSize = 18.sp
            )
        },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                Text(
                    "Installed: ${BuildConfig.APP_VERSION}  ->  New: v${info.latestVersion}$sizeMb",
                    color = Color(0xFFCBD5E1),
                    fontSize = 12.sp,
                    fontWeight = FontWeight.SemiBold
                )
                if (info.releaseTitle.isNotBlank()) {
                    Text(info.releaseTitle, color = SkyBlue, fontSize = 12.sp, fontWeight = FontWeight.Bold)
                }
                if (info.releaseNotes.isNotBlank()) {
                    Text(
                        info.releaseNotes,
                        color = Color(0xFFE2E8F0),
                        fontSize = 12.sp,
                        maxLines = 8,
                        overflow = TextOverflow.Ellipsis
                    )
                }
                if (downloading) {
                    Spacer(modifier = Modifier.height(4.dp))
                    LinearProgressIndicator(
                        progress = { (progressPct.coerceIn(0, 100)) / 100f },
                        modifier = Modifier.fillMaxWidth(),
                        color = Emerald
                    )
                    Text("Downloading APK... $progressPct%", color = SkyBlue, fontSize = 12.sp)
                }
                if (errorTxt != null) {
                    Text(errorTxt!!, color = RedBusy, fontSize = 12.sp)
                }
            }
        },
        confirmButton = {
            Button(
                enabled = !downloading,
                colors = ButtonDefaults.buttonColors(containerColor = Emerald),
                onClick = {
                    if (!info.androidAvailable) {
                        val uri = Uri.parse(info.githubReleasesUrl)
                        context.startActivity(Intent(Intent.ACTION_VIEW, uri))
                        onDismiss()
                        return@Button
                    }
                    downloading = true
                    progressPct = 0
                    errorTxt = null
                    scope.launch {
                        try {
                            val outFile = File(File(context.cacheDir, "updates"), info.androidFilename)
                            api.downloadAndroidUpdateApk(outFile, info.androidDownloadUrl) { pct ->
                                progressPct = pct
                            }
                            launchApkInstaller(context, outFile)
                            downloading = false
                            onDismiss()
                        } catch (e: Exception) {
                            downloading = false
                            errorTxt = e.message ?: "Update download failed"
                        }
                    }
                }
            ) {
                Text(
                    if (downloading) "Downloading..." else if (info.androidAvailable) "Download & Install" else "Open Releases",
                    color = Color.White,
                    fontWeight = FontWeight.Bold
                )
            }
        },
        dismissButton = {
            if (!downloading) {
                TextButton(onClick = onDismiss) {
                    Text("Later", color = Color(0xFF94A3B8))
                }
            }
        }
    )
}

@Composable
fun LoginScreen(
    api: ApiClient,
    initialServer: String,
    initialUser: String,
    onLogin: suspend (String, String, String) -> Unit
) {
    val scope = rememberCoroutineScope()
    var serverUrl by remember { mutableStateOf(initialServer) }
    var username by remember { mutableStateOf(initialUser) }
    var password by remember { mutableStateOf("") }
    var loading by remember { mutableStateOf(false) }
    var errorMsg by remember { mutableStateOf<String?>(null) }
    var availableUpdate by remember { mutableStateOf<AppVersionInfo?>(null) }
    var showUpdateDialog by remember { mutableStateOf(false) }

    LaunchedEffect(serverUrl) {
        delay(350)
        try {
            api.baseUrl = serverUrl
            val info = api.getAppVersion()
            if (isNewerAppVersion(info.latestVersion, BuildConfig.VERSION_NAME)) {
                availableUpdate = info
                showUpdateDialog = true
            } else {
                availableUpdate = null
            }
        } catch (_: Exception) { }
    }

    if (showUpdateDialog && availableUpdate != null) {
        AppUpdateDialog(api = api, info = availableUpdate!!, onDismiss = { showUpdateDialog = false })
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(20.dp),
        verticalArrangement = Arrangement.Center,
        horizontalAlignment = Alignment.CenterHorizontally
    ) {
        Card(
            colors = CardDefaults.cardColors(containerColor = CardDark),
            border = BorderStroke(1.dp, BorderDark),
            shape = RoundedCornerShape(18.dp),
            modifier = Modifier.fillMaxWidth()
        ) {
            Column(modifier = Modifier.padding(22.dp)) {
                Text(
                    "NGNC Engineer Console ${BuildConfig.APP_VERSION}",
                    fontSize = 21.sp,
                    fontWeight = FontWeight.Bold,
                    color = Color.White
                )
                Text(
                    "Quick Task Entry, Break Mode & Live Duty Status",
                    fontSize = 12.sp,
                    color = Color(0xFF94A3B8),
                    modifier = Modifier.padding(top = 4.dp, bottom = 16.dp)
                )

                OutlinedTextField(
                    value = serverUrl,
                    onValueChange = { serverUrl = it },
                    label = { Text("Server URL") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Row(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 6.dp, bottom = 10.dp)
                ) {
                    OutlinedButton(
                        onClick = { serverUrl = "https://203.76.96.218:30443" },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(vertical = 4.dp)
                    ) { Text("Live HTTPS", fontSize = 11.sp) }
                    OutlinedButton(
                        onClick = { serverUrl = "http://10.0.2.2:5050" },
                        modifier = Modifier.weight(1f),
                        contentPadding = PaddingValues(vertical = 4.dp)
                    ) { Text("Emulator Local", fontSize = 11.sp) }
                }

                OutlinedTextField(
                    value = username,
                    onValueChange = { username = it },
                    label = { Text("Username") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )
                Spacer(modifier = Modifier.height(10.dp))
                OutlinedTextField(
                    value = password,
                    onValueChange = { password = it },
                    label = { Text("Password") },
                    visualTransformation = PasswordVisualTransformation(),
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth()
                )

                if (errorMsg != null) {
                    Text(
                        errorMsg!!,
                        color = RedBusy,
                        fontSize = 12.sp,
                        modifier = Modifier.padding(top = 10.dp)
                    )
                }

                Button(
                    onClick = {
                        if (username.isBlank() || password.isBlank()) {
                            errorMsg = "Enter username and password"
                            return@Button
                        }
                        loading = true
                        errorMsg = null
                        scope.launch {
                            try {
                                onLogin(serverUrl.trim(), username.trim(), password)
                            } catch (e: Exception) {
                                errorMsg = e.message ?: "Connection failed"
                            } finally {
                                loading = false
                            }
                        }
                    },
                    enabled = !loading,
                    colors = ButtonDefaults.buttonColors(containerColor = Emerald),
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(top = 16.dp)
                        .height(48.dp)
                ) {
                    Text(
                        if (loading) "Signing In..." else "Sign In",
                        fontWeight = FontWeight.Bold,
                        color = Color.White
                    )
                }

                if (availableUpdate != null) {
                    Spacer(modifier = Modifier.height(10.dp))
                    Card(
                        colors = CardDefaults.cardColors(containerColor = Color(0xFF78350F)),
                        border = BorderStroke(1.dp, OrangeBreak),
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .clickable { showUpdateDialog = true }
                    ) {
                        Text(
                            "New Update v${availableUpdate!!.latestVersion} Available · Tap to Upgrade",
                            color = Color(0xFFFEF3C7),
                            fontSize = 12.sp,
                            fontWeight = FontWeight.Bold,
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 9.dp)
                        )
                    }
                }
            }
        }
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun MainDashboardScreen(
    api: ApiClient,
    session: UserSession,
    onLogout: () -> Unit
) {
    val scope = rememberCoroutineScope()
    var selectedTab by remember { mutableIntStateOf(0) }
    var activeBreak by remember { mutableStateOf(session.activeBreak) }
    var dutyStatus by remember { mutableStateOf<DutyStatusSnapshot?>(null) }
    var myActiveTasks by remember { mutableStateOf<List<TaskItem>>(emptyList()) }
    var waFeed by remember { mutableStateOf<WaFeedSnapshot?>(null) }
    var waDomainFilter by remember { mutableStateOf("relevant") }
    var toastMsg by remember { mutableStateOf("Connected to ${api.baseUrl}") }
    var toastIsError by remember { mutableStateOf(false) }
    var localBreakExtraSec by remember { mutableIntStateOf(0) }
    var availableUpdate by remember { mutableStateOf<AppVersionInfo?>(null) }
    var showUpdateDialog by remember { mutableStateOf(false) }
    var promptedUpdateVer by remember { mutableStateOf("") }

    suspend fun checkForAppUpdate(autoPrompt: Boolean) {
        try {
            val info = api.getAppVersion()
            if (isNewerAppVersion(info.latestVersion, BuildConfig.VERSION_NAME)) {
                availableUpdate = info
                if (autoPrompt && promptedUpdateVer != info.latestVersion) {
                    promptedUpdateVer = info.latestVersion
                    showUpdateDialog = true
                }
            }
        } catch (_: Exception) { }
    }

    suspend fun refreshAll() {
        try {
            val hbBreak = api.heartbeat(session.username)
            val ds = api.getDutyStatus(session.username)
            val tasks = api.getMyActiveTasks(session.name)
            activeBreak = hbBreak
            localBreakExtraSec = 0
            dutyStatus = ds
            myActiveTasks = tasks
            try {
                waFeed = api.getWhatsappFeed(waDomainFilter)
            } catch (e: UnauthorizedException) {
                throw e
            } catch (_: Exception) { }
        } catch (e: UnauthorizedException) {
            onLogout()
        } catch (e: Exception) {
            toastMsg = e.message ?: "Sync error"
            toastIsError = true
        }
    }

    LaunchedEffect(session.username) {
        refreshAll()
        checkForAppUpdate(autoPrompt = true)
        var ticks = 0
        while (true) {
            delay(10_000)
            ticks += 1
            refreshAll()
            if (ticks % 30 == 0) {
                checkForAppUpdate(autoPrompt = true)
            }
        }
    }

    if (showUpdateDialog && availableUpdate != null) {
        AppUpdateDialog(api = api, info = availableUpdate!!, onDismiss = { showUpdateDialog = false })
    }

    LaunchedEffect(activeBreak?.id) {
        while (activeBreak != null) {
            delay(1000)
            localBreakExtraSec += 1
        }
    }

    Scaffold(
        containerColor = BgDark,
        topBar = {
            Column(modifier = Modifier.background(Color(0xFF0F172A))) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            "${session.name} · ${BuildConfig.APP_VERSION}",
                            fontSize = 17.sp,
                            fontWeight = FontWeight.Bold,
                            color = Color.White
                        )
                        Text(
                            toastMsg,
                            fontSize = 11.sp,
                            color = if (toastIsError) RedBusy else Color(0xFF94A3B8),
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                        IconButton(onClick = { scope.launch { refreshAll(); checkForAppUpdate(autoPrompt = false) } }) {
                            Icon(Icons.Default.Refresh, contentDescription = "Refresh", tint = SkyBlue)
                        }
                        IconButton(onClick = onLogout) {
                            Icon(Icons.Default.Logout, contentDescription = "Logout", tint = RedBusy)
                        }
                    }
                }

                if (availableUpdate != null) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 2.dp)
                            .background(Color(0xFF92400E), RoundedCornerShape(8.dp))
                            .clickable { showUpdateDialog = true }
                            .padding(horizontal = 12.dp, vertical = 6.dp)
                    ) {
                        Text(
                            "New Version v${availableUpdate!!.latestVersion} Ready (Current ${BuildConfig.APP_VERSION}) · Tap to Upgrade",
                            color = Color(0xFFFEF3C7),
                            fontSize = 11.sp,
                            fontWeight = FontWeight.Bold
                        )
                    }
                }

                // Live Status Banner
                val (badgeBg, badgeFg, badgeTxt) = when {
                    activeBreak != null -> {
                        val totalSec = (activeBreak?.elapsedSeconds ?: 0) + localBreakExtraSec
                        val mins = totalSec / 60
                        val secs = totalSec % 60
                        Triple(
                            Color(0xFF7C2D12),
                            Color(0xFFFDBA74),
                            "BREAK MODE: ${activeBreak!!.category} (${String.format("%02d:%02d", mins, secs)})"
                        )
                    }
                    myActiveTasks.isNotEmpty() -> Triple(
                        Color(0xFF1E3A8A),
                        Color(0xFF93C5FD),
                        "ONLINE · BUSY (${myActiveTasks.size} active task)"
                    )
                    else -> Triple(
                        Color(0xFF065F46),
                        Color(0xFF6EE7B7),
                        "ONLINE · AVAILABLE"
                    )
                }

                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp)
                        .padding(bottom = 10.dp)
                        .background(badgeBg, RoundedCornerShape(10.dp))
                        .padding(horizontal = 12.dp, vertical = 8.dp)
                ) {
                    Text(badgeTxt, color = badgeFg, fontWeight = FontWeight.Bold, fontSize = 13.sp)
                }
            }
        },
        bottomBar = {
            NavigationBar(containerColor = Color(0xFF0F172A)) {
                NavigationBarItem(
                    selected = selectedTab == 0,
                    onClick = { selectedTab = 0 },
                    icon = { Icon(Icons.Default.TouchApp, contentDescription = null) },
                    label = { Text("Quick Actions") }
                )
                NavigationBarItem(
                    selected = selectedTab == 1,
                    onClick = {
                        selectedTab = 1
                        scope.launch { refreshAll() }
                    },
                    icon = { Icon(Icons.Default.Dashboard, contentDescription = null) },
                    label = { Text("Status & Breaks") }
                )
                NavigationBarItem(
                    selected = selectedTab == 2,
                    onClick = {
                        selectedTab = 2
                        scope.launch { refreshAll() }
                    },
                    icon = { Icon(Icons.Default.Chat, contentDescription = null) },
                    label = { Text("WA Ops") }
                )
            }
        }
    ) { padding ->
        if (selectedTab == 0) {
            QuickActionsTab(
                modifier = Modifier.padding(padding),
                activeBreak = activeBreak,
                myActiveTasks = myActiveTasks,
                onStartBreak = { cat ->
                    scope.launch {
                        try {
                            val res = api.startBreak(session.username, session.name, cat)
                            activeBreak = res.activeBreak
                            localBreakExtraSec = 0
                            toastMsg = res.message
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Break error"
                            toastIsError = true
                        }
                    }
                },
                onBackOnline = {
                    scope.launch {
                        try {
                            val res = api.endBreakBack(session.username)
                            activeBreak = null
                            localBreakExtraSec = 0
                            toastMsg = res.message
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Error returning online"
                            toastIsError = true
                        }
                    }
                },
                onCreateTask = { desc, status ->
                    scope.launch {
                        try {
                            val t = api.createTask(desc, session.name, status)
                            toastMsg = "${t.id} ($status): ${t.description}"
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Task error"
                            toastIsError = true
                        }
                    }
                },
                onFinishTask = { taskId ->
                    scope.launch {
                        try {
                            val t = api.completeTask(taskId)
                            toastMsg = "Completed ${t.id} (${t.duration})"
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Finish error"
                            toastIsError = true
                        }
                    }
                },
                onQuickFinish = {
                    scope.launch {
                        try {
                            toastMsg = api.quickFinish(session.username, session.name)
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "No active task"
                            toastIsError = true
                        }
                    }
                }
            )
        } else if (selectedTab == 1) {
            StatusDashboardTab(
                modifier = Modifier.padding(padding),
                dutyStatus = dutyStatus
            )
        } else {
            WhatsAppOpsTab(
                modifier = Modifier.padding(padding),
                feed = waFeed,
                selectedDomain = waDomainFilter,
                onSelectDomain = { dom ->
                    waDomainFilter = dom
                    scope.launch { refreshAll() }
                },
                onCreateTask = { msgId ->
                    scope.launch {
                        try {
                            toastMsg = api.createTaskFromWhatsapp(msgId, session.name)
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Failed to create task"
                            toastIsError = true
                        }
                    }
                },
                onAckStatus = { msgId, st ->
                    scope.launch {
                        try {
                            toastMsg = api.setWhatsappAckStatus(msgId, st)
                            toastIsError = false
                            refreshAll()
                        } catch (e: Exception) {
                            toastMsg = e.message ?: "Update failed"
                            toastIsError = true
                        }
                    }
                }
            )
        }
    }
}

@Composable
fun QuickActionsTab(
    modifier: Modifier = Modifier,
    activeBreak: ActiveBreak?,
    myActiveTasks: List<TaskItem>,
    onStartBreak: (String) -> Unit,
    onBackOnline: () -> Unit,
    onCreateTask: (String, String) -> Unit,
    onFinishTask: (String) -> Unit,
    onQuickFinish: () -> Unit
) {
    var autoStartOnTap by remember { mutableStateOf(true) }
    var ticketRef by remember { mutableStateOf("") }
    var customNote by remember { mutableStateOf("") }

    fun fullDesc(base: String): String {
        val r = ticketRef.trim()
        return if (r.isNotEmpty() && !base.lowercase().contains(r.lowercase())) "[$r] $base" else base
    }

    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        contentPadding = PaddingValues(vertical = 10.dp)
    ) {
        // Break Mode Buttons Card
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = CardDark),
                border = BorderStroke(1.dp, BorderDark),
                shape = RoundedCornerShape(14.dp)
            ) {
                Column(modifier = Modifier.padding(12.dp)) {
                    Text("Break Mode (1-Tap)", fontWeight = FontWeight.Bold, fontSize = 14.sp)
                    Spacer(modifier = Modifier.height(8.dp))
                    for (rowItems in BREAK_BUTTONS.chunked(2)) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(bottom = 6.dp)
                        ) {
                            rowItems.forEach { cat ->
                                val isActive = activeBreak?.category == cat
                                Button(
                                    onClick = { onStartBreak(cat) },
                                    colors = ButtonDefaults.buttonColors(
                                        containerColor = if (isActive) OrangeBreak else Color(0xFF1E293B)
                                    ),
                                    border = BorderStroke(1.dp, OrangeBreak),
                                    shape = RoundedCornerShape(10.dp),
                                    modifier = Modifier
                                        .weight(1f)
                                        .height(42.dp),
                                    contentPadding = PaddingValues(horizontal = 6.dp)
                                ) {
                                    Text(cat, fontSize = 12.sp, fontWeight = FontWeight.Bold, maxLines = 1)
                                }
                            }
                        }
                    }

                    Button(
                        onClick = onBackOnline,
                        enabled = activeBreak != null,
                        colors = ButtonDefaults.buttonColors(
                            containerColor = Emerald,
                            disabledContainerColor = Color(0xFF1E293B)
                        ),
                        shape = RoundedCornerShape(10.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 4.dp)
                            .height(46.dp)
                    ) {
                        Icon(Icons.Default.Replay, contentDescription = null, tint = Color.White)
                        Spacer(modifier = Modifier.width(6.dp))
                        Text("BACK (GO ONLINE)", fontWeight = FontWeight.Bold, color = Color.White)
                    }
                }
            }
        }

        // Easy Task Entry Card
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = CardDark),
                border = BorderStroke(1.dp, BorderDark),
                shape = RoundedCornerShape(14.dp)
            ) {
                Column(modifier = Modifier.padding(12.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text("Easy Task Entry", fontWeight = FontWeight.Bold, fontSize = 14.sp)
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("1-Tap Start", fontSize = 11.sp, color = Color(0xFF94A3B8))
                            Spacer(modifier = Modifier.width(4.dp))
                            Switch(checked = autoStartOnTap, onCheckedChange = { autoStartOnTap = it })
                        }
                    }

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                        OutlinedTextField(
                            value = ticketRef,
                            onValueChange = { ticketRef = it },
                            label = { Text("Ticket/CR", fontSize = 11.sp) },
                            singleLine = true,
                            modifier = Modifier.weight(0.38f)
                        )
                        OutlinedTextField(
                            value = customNote,
                            onValueChange = { customNote = it },
                            label = { Text("Optional details", fontSize = 11.sp) },
                            singleLine = true,
                            modifier = Modifier.weight(0.62f)
                        )
                    }

                    Spacer(modifier = Modifier.height(10.dp))
                    for (pair in TASK_PRESETS.chunked(2)) {
                        Row(
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(bottom = 6.dp)
                        ) {
                            pair.forEach { (label, desc) ->
                                OutlinedButton(
                                    onClick = {
                                        val finalDesc = fullDesc(desc)
                                        if (autoStartOnTap) {
                                            onCreateTask(finalDesc, "In Progress")
                                            ticketRef = ""
                                            customNote = ""
                                        } else {
                                            customNote = finalDesc
                                        }
                                    },
                                    border = BorderStroke(1.dp, SkyBlue),
                                    shape = RoundedCornerShape(10.dp),
                                    modifier = Modifier
                                        .weight(1f)
                                        .height(40.dp),
                                    contentPadding = PaddingValues(horizontal = 6.dp)
                                ) {
                                    Text(label, fontSize = 11.sp, color = SkyBlue, maxLines = 1, overflow = TextOverflow.Ellipsis)
                                }
                            }
                        }
                    }

                    Row(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(top = 6.dp)
                    ) {
                        Button(
                            onClick = {
                                val d = customNote.trim()
                                if (d.isNotEmpty()) {
                                    onCreateTask(fullDesc(d), "In Progress")
                                    ticketRef = ""
                                    customNote = ""
                                }
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF2563EB)),
                            modifier = Modifier.weight(1f)
                        ) { Text("Start", fontSize = 12.sp, fontWeight = FontWeight.Bold) }

                        Button(
                            onClick = onQuickFinish,
                            colors = ButtonDefaults.buttonColors(containerColor = Emerald),
                            modifier = Modifier.weight(1f)
                        ) { Text("Finish", fontSize = 12.sp, fontWeight = FontWeight.Bold) }

                        Button(
                            onClick = {
                                val d = customNote.trim()
                                if (d.isNotEmpty()) {
                                    onCreateTask(fullDesc(d), "Completed")
                                    ticketRef = ""
                                    customNote = ""
                                }
                            },
                            colors = ButtonDefaults.buttonColors(containerColor = Color(0xFF0891B2)),
                            modifier = Modifier.weight(1f)
                        ) { Text("Done", fontSize = 12.sp, fontWeight = FontWeight.Bold) }
                    }
                }
            }
        }

        // My Running Tasks
        item {
            Text(
                "My Active Tasks (${myActiveTasks.size})",
                fontWeight = FontWeight.Bold,
                fontSize = 14.sp,
                modifier = Modifier.padding(top = 4.dp)
            )
        }

        if (myActiveTasks.isEmpty()) {
            item {
                Text(
                    "No active task running. Tap any preset above to start.",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp,
                    modifier = Modifier.padding(bottom = 12.dp)
                )
            }
        } else {
            items(myActiveTasks, key = { it.id }) { task ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = CardDark),
                    border = BorderStroke(1.dp, BorderDark),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("${task.id} · ${task.startTime}", fontSize = 11.sp, color = SkyBlue, fontWeight = FontWeight.Bold)
                            Text(task.description, fontSize = 13.sp, color = Color.White)
                        }
                        Spacer(modifier = Modifier.width(8.dp))
                        Button(
                            onClick = { onFinishTask(task.id) },
                            colors = ButtonDefaults.buttonColors(containerColor = Emerald),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 6.dp)
                        ) {
                            Text("Finish", fontSize = 12.sp, fontWeight = FontWeight.Bold)
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun StatusDashboardTab(
    modifier: Modifier = Modifier,
    dutyStatus: DutyStatusSnapshot?
) {
    if (dutyStatus == null) {
        Box(modifier = modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
            CircularProgressIndicator(color = SkyBlue)
        }
        return
    }

    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        contentPadding = PaddingValues(vertical = 10.dp)
    ) {
        // KPI Cards
        item {
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                KpiMiniCard("On Duty", dutyStatus.onDutyCount.toString(), SkyBlue, Modifier.weight(1f))
                KpiMiniCard("Available", dutyStatus.availableCount.toString(), Emerald, Modifier.weight(1f))
            }
            Spacer(modifier = Modifier.height(8.dp))
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp), modifier = Modifier.fillMaxWidth()) {
                KpiMiniCard("Busy", dutyStatus.busyCount.toString(), RedBusy, Modifier.weight(1f))
                KpiMiniCard("Break Mode", dutyStatus.breakCount.toString(), OrangeBreak, Modifier.weight(1f))
            }
        }

        // Engineers On Duty
        item {
            Text(
                "Engineers On Duty (${dutyStatus.date})",
                fontWeight = FontWeight.Bold,
                fontSize = 15.sp,
                modifier = Modifier.padding(top = 4.dp)
            )
        }

        if (dutyStatus.engineers.isEmpty()) {
            item {
                Text("No engineers currently on duty.", color = Color(0xFF94A3B8), fontSize = 12.sp)
            }
        } else {
            items(dutyStatus.engineers, key = { it.username }) { eng ->
                val pillColor = when (eng.state) {
                    "available" -> Emerald
                    "busy" -> RedBusy
                    "break" -> OrangeBreak
                    else -> YellowOffline
                }
                val detail = when {
                    eng.state == "break" && eng.activeBreak != null ->
                        "Break Mode: ${eng.activeBreak.category} (${eng.activeBreak.elapsedFormatted})"
                    eng.state == "busy" && eng.activeTasks.isNotEmpty() ->
                        eng.activeTasks.joinToString(" | ") { "${it.id}: ${it.description}" }
                    eng.state == "available" -> "Available to engage any task"
                    else -> if (eng.shiftCode.isNotEmpty()) "Shift ${eng.shiftCode} (${eng.shiftStart}-${eng.shiftEnd}) · Offline" else "Offline"
                }

                Card(
                    colors = CardDefaults.cardColors(containerColor = CardDark),
                    border = BorderStroke(1.dp, BorderDark),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(eng.name, fontWeight = FontWeight.Bold, fontSize = 14.sp, color = Color.White)
                            Text(detail, fontSize = 12.sp, color = Color(0xFFCBD5E1))
                        }
                        Spacer(modifier = Modifier.width(8.dp))
                        Surface(
                            color = pillColor.copy(alpha = 0.18f),
                            shape = RoundedCornerShape(20.dp),
                            border = BorderStroke(1.dp, pillColor)
                        ) {
                            Text(
                                eng.stateLabel,
                                color = pillColor,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold,
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp)
                            )
                        }
                    }
                }
            }
        }

        // Category-Wise Break Summary
        item {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(top = 6.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text("Today's Break Summary", fontWeight = FontWeight.Bold, fontSize = 15.sp)
                Text(
                    "${dutyStatus.breakTotalCount} breaks · ${dutyStatus.breakTotalMinutes}m (${dutyStatus.breakTotalHours}h)",
                    fontSize = 12.sp,
                    fontWeight = FontWeight.Bold,
                    color = OrangeBreak
                )
            }
        }

        items(dutyStatus.breakCategoriesToday, key = { it.category }) { cat ->
            Card(
                colors = CardDefaults.cardColors(containerColor = CardDark),
                border = BorderStroke(1.dp, BorderDark),
                shape = RoundedCornerShape(10.dp)
            ) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(cat.category, fontWeight = FontWeight.SemiBold, fontSize = 13.sp)
                    Text(
                        "${cat.count}x · ${cat.formatted} (${cat.totalMinutes}m / ${cat.totalHours}h)",
                        color = if (cat.count > 0) OrangeBreak else Color(0xFF64748B),
                        fontWeight = FontWeight.Bold,
                        fontSize = 12.sp
                    )
                }
            }
        }

        if (dutyStatus.breakByEngineerToday.isNotEmpty()) {
            item {
                Text(
                    "Engineer-Wise Breaks Today",
                    fontWeight = FontWeight.Bold,
                    fontSize = 14.sp,
                    modifier = Modifier.padding(top = 6.dp)
                )
            }
            items(dutyStatus.breakByEngineerToday, key = { it.engineerName }) { eb ->
                Card(
                    colors = CardDefaults.cardColors(containerColor = CardDark),
                    border = BorderStroke(1.dp, BorderDark),
                    shape = RoundedCornerShape(10.dp)
                ) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 9.dp),
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Text(eb.engineerName, fontWeight = FontWeight.Medium, fontSize = 13.sp)
                        Text(
                            "${eb.totalCount} breaks · ${eb.formatted} (${eb.totalMinutes}m)",
                            color = Color(0xFFCBD5E1),
                            fontSize = 12.sp
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun KpiMiniCard(title: String, value: String, color: Color, modifier: Modifier = Modifier) {
    Card(
        colors = CardDefaults.cardColors(containerColor = CardDark),
        border = BorderStroke(1.dp, BorderDark),
        shape = RoundedCornerShape(12.dp),
        modifier = modifier
    ) {
        Column(modifier = Modifier.padding(12.dp)) {
            Text(title, fontSize = 11.sp, color = Color(0xFF94A3B8), fontWeight = FontWeight.SemiBold)
            Text(value, fontSize = 24.sp, color = color, fontWeight = FontWeight.Bold)
        }
    }
}

@Composable
fun WhatsAppOpsTab(
    modifier: Modifier = Modifier,
    feed: WaFeedSnapshot?,
    selectedDomain: String,
    onSelectDomain: (String) -> Unit,
    onCreateTask: (Int) -> Unit,
    onAckStatus: (Int, String) -> Unit
) {
    LazyColumn(
        modifier = modifier
            .fillMaxSize()
            .padding(horizontal = 12.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
        contentPadding = PaddingValues(vertical = 10.dp)
    ) {
        item {
            Card(
                colors = CardDefaults.cardColors(containerColor = CardDark),
                border = BorderStroke(1.dp, BorderDark),
                shape = RoundedCornerShape(12.dp)
            ) {
                Column(modifier = Modifier.padding(12.dp)) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Text("WA Bridge: ${feed?.bridgeStatus ?: "checking"}", fontWeight = FontWeight.Bold, fontSize = 13.sp, color = SkyBlue)
                        Text(
                            "Unread: ${feed?.unreadCount ?: 0} · Ack: ${feed?.acknowledgedCount ?: 0} · Done: ${feed?.solvedCount ?: 0}",
                            fontSize = 11.sp,
                            color = Emerald,
                            fontWeight = FontWeight.Bold
                        )
                    }
                    Text(
                        "Unread — Inst: ${feed?.todayInstallation ?: 0} · TS: ${feed?.todayTroubleshoot ?: 0} · SAT: ${feed?.todaySat ?: 0}",
                        fontSize = 11.sp,
                        color = Color(0xFF94A3B8),
                        modifier = Modifier.padding(top = 2.dp)
                    )
                    Spacer(modifier = Modifier.height(8.dp))
                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp), modifier = Modifier.fillMaxWidth()) {
                        listOf("relevant" to "All", "installation" to "Install", "troubleshoot" to "T-Shoot", "sat" to "SAT").forEach { (key, label) ->
                            val active = selectedDomain == key
                            OutlinedButton(
                                onClick = { onSelectDomain(key) },
                                colors = ButtonDefaults.outlinedButtonColors(
                                    containerColor = if (active) Color(0xFF0284C7) else Color(0xFF1E293B),
                                    contentColor = Color.White
                                ),
                                modifier = Modifier.weight(1f),
                                contentPadding = PaddingValues(vertical = 6.dp)
                            ) {
                                Text(label, fontSize = 11.sp, fontWeight = FontWeight.Bold, color = Color.White)
                            }
                        }
                    }
                }
            }
        }

        val msgs = feed?.messages ?: emptyList()
        if (msgs.isEmpty()) {
            item {
                Text(
                    "No matching NGNC Installation or Troubleshoot WhatsApp messages yet.",
                    color = Color(0xFF94A3B8),
                    fontSize = 12.sp,
                    modifier = Modifier.padding(12.dp)
                )
            }
        } else {
            items(msgs, key = { it.id }) { m ->
                val accent = when (m.ngncDomain) {
                    "installation" -> SkyBlue
                    "troubleshoot" -> OrangeBreak
                    "sat" -> Color(0xFFC084FC)
                    else -> Color(0xFF64748B)
                }
                Card(
                    colors = CardDefaults.cardColors(containerColor = CardDark),
                    border = BorderStroke(1.dp, accent.copy(alpha = 0.6f)),
                    shape = RoundedCornerShape(12.dp)
                ) {
                    Column(modifier = Modifier.padding(12.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Text(
                                "[${m.ackStatus.uppercase()}] [${m.ngncDomain.uppercase()}] ${m.categoryLabel}",
                                color = when (m.ackStatus) {
                                    "solved" -> Emerald
                                    "acknowledged" -> OrangeBreak
                                    "unread" -> Color(0xFFF87171)
                                    else -> accent
                                },
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold
                            )
                            Text(m.createdAt.substringAfter(" "), color = Color(0xFF94A3B8), fontSize = 11.sp)
                        }
                        Text(
                            "${m.chatTitle} · ${m.senderName.ifBlank { m.senderPhone }}",
                            color = Color.White,
                            fontWeight = FontWeight.SemiBold,
                            fontSize = 12.sp,
                            modifier = Modifier.padding(top = 2.dp)
                        )
                        if (m.ackStatus == "acknowledged" && m.ackedBy.isNotEmpty()) {
                            Text("Acked by ${m.ackedBy}", color = OrangeBreak, fontSize = 11.sp)
                        } else if (m.ackStatus == "solved" && m.solvedBy.isNotEmpty()) {
                            Text("Solved by ${m.solvedBy}", color = Emerald, fontSize = 11.sp)
                        }
                        if (m.extractedIds.isNotEmpty()) {
                            Text(
                                "IDs: ${m.extractedIds.joinToString(", ")}",
                                color = Emerald,
                                fontSize = 11.sp,
                                fontWeight = FontWeight.Bold
                            )
                        }
                        Text(
                            m.body,
                            color = Color(0xFFE2E8F0),
                            fontSize = 13.sp,
                            modifier = Modifier.padding(vertical = 6.dp)
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(6.dp, Alignment.End),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            if (!m.isStaffSender && m.ackStatus == "unread") {
                                OutlinedButton(
                                    onClick = { onAckStatus(m.id, "acknowledged") },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)
                                ) {
                                    Text("Ack", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = OrangeBreak)
                                }
                            }
                            if (!m.isStaffSender && m.ackStatus != "solved") {
                                OutlinedButton(
                                    onClick = { onAckStatus(m.id, "solved") },
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp)
                                ) {
                                    Text("Solved", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = Emerald)
                                }
                            }
                            if (m.linkedTaskId.isNotEmpty()) {
                                Text("Linked: ${m.linkedTaskId}", color = Color(0xFFD8B4FE), fontWeight = FontWeight.Bold, fontSize = 12.sp)
                            } else {
                                Button(
                                    onClick = { onCreateTask(m.id) },
                                    colors = ButtonDefaults.buttonColors(containerColor = Emerald),
                                    contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp)
                                ) {
                                    Text("+ Start Task", fontSize = 11.sp, fontWeight = FontWeight.Bold, color = Color.White)
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
