package io.github.ballenarcas.cielith

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AddressTest {
    @Test
    fun `keeps only the origin`() {
        val wanted = "https://server.example.ts.net"
        assertEquals(wanted, originOf(" server.example.ts.net ", local = false))
        assertEquals(wanted, originOf("HTTPS://Server.example.ts.net:443/mail?a=1#b", local = false))
        assertEquals("$wanted:8443", originOf("$wanted:8443/", local = false))
    }

    @Test
    fun `refuses what is not https`() {
        for (typed in listOf(
            "", "   ", "https://", "http://server.example.ts.net", "javascript:alert(1)",
            "file:///sdcard/a.html", "http://localhost:8420", "https://good.example@bad.example",
        )) assertNull(typed, originOf(typed, local = false))
    }

    @Test
    fun `lets a developer use this device`() {
        assertEquals("http://localhost:8420", originOf("http://localhost:8420", local = true))
        assertNull(originOf("http://localhost.bad.example", local = true))
    }
}
