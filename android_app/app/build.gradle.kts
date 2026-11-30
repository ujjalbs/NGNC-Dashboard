plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
    id("org.jetbrains.kotlin.plugin.compose")
}

android {
    namespace = "com.link3.ngncdashboard"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.link3.ngncdashboard"
        minSdk = 26
        targetSdk = 35
        val versionFile = rootProject.file("../VERSION")
        val resolvedVer = if (versionFile.exists()) versionFile.readText().trim().removePrefix("v") else "1.8.0"
        val verParts = resolvedVer.split(".").mapNotNull { it.toIntOrNull() }
        val computedCode = if (verParts.size == 3) (verParts[0] * 10000 + verParts[1] * 100 + verParts[2]) else 10800
        versionCode = computedCode
        versionName = resolvedVer
        buildConfigField("String", "APP_VERSION", "\"v$resolvedVer\"")
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro"
            )
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}

dependencies {
    implementation("androidx.core:core-ktx:1.15.0")
    implementation("androidx.lifecycle:lifecycle-runtime-ktx:2.8.7")
    implementation("androidx.activity:activity-compose:1.10.0")

    implementation(platform("androidx.compose:compose-bom:2024.12.01"))
    implementation("androidx.compose.ui:ui")
    implementation("androidx.compose.ui:ui-graphics")
    implementation("androidx.compose.ui:ui-tooling-preview")
    implementation("androidx.compose.material3:material3")
    implementation("androidx.compose.material:material-icons-extended")

    implementation("com.squareup.okhttp3:okhttp:4.12.0")
}
