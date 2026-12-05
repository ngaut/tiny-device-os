#include "../../../common/badge_hal/touch_irq.h"
#include <assert.h>

int main(void)
{
    atomic_uint pending = 0;
    assert(!touch_irq_take(&pending, false));
    touch_irq_record(&pending);
    assert(touch_irq_take(&pending, false)); /* pulse ended before the task woke */
    assert(!touch_irq_take(&pending, false));
    touch_irq_record(&pending);
    assert(touch_irq_take(&pending, true));
    assert(!touch_irq_take(&pending, false));
    assert(touch_irq_take(&pending, true));  /* level wake from sleep */
}
