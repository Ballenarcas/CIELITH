plugins {
    id("com.android.application") version "9.5.3"
}

// The release workflow gives the version of the tag, such as 0.9.0.
val version = System.getenv("APP_VERSION") ?: "0.0.0"
val keystore: String? = System.getenv("ANDROID_KEYSTORE")

android {
    namespace = "io.github.ballenarcas.cielith"
    compileSdk = 36

    defaultConfig {
        applicationId = "io.github.ballenarcas.cielith"
        minSdk = 26
        targetSdk = 36
        // Android only installs over a lower one. The 1 is for 0.0.0.
        versionCode = version.split(".").fold(0) { code, part -> code * 1000 + part.toInt() } + 1
        versionName = version
    }

    signingConfigs {
        if (keystore != null) {
            create("release") {
                storeFile = file(keystore)
                storePassword = System.getenv("ANDROID_KEYSTORE_PASSWORD")
                keyAlias = "cielith"
                keyPassword = storePassword
            }
        }
    }

    buildTypes {
        release {
            signingConfig = signingConfigs.findByName("release")
        }
        debug {
            // Installs next to the released one, which has another signature.
            applicationIdSuffix = ".debug"
        }
    }

    buildFeatures {
        buildConfig = true
    }
}

dependencies {
    implementation("androidx.activity:activity:1.13.1")
    implementation("androidx.webkit:webkit:1.18.0")
    // Web Push through Google's push service, without a Firebase account or its library.
    implementation("org.unifiedpush.android:connector:3.3.6")
    implementation("org.unifiedpush.android:embedded-fcm-distributor:3.1.0")
    testImplementation("junit:junit:4.13.2")
}
