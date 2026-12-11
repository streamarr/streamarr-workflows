import static org.junit.Assert.assertEquals;

import org.apache.commons.lang3.StringUtils;
import org.junit.Test;

public class CacheFixtureTest {
    @Test
    public void loadsTheCachedDependency() {
        assertEquals("Maven", StringUtils.capitalize("maven"));
    }
}
