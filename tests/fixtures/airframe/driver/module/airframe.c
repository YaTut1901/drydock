// SPDX-License-Identifier: GPL-2.0
/*
 * I2C client for the drydock airframe peripheral.
 * Register bytes are produced by the scene component; this driver only binds.
 */
#include <linux/i2c.h>
#include <linux/module.h>

struct airframe {
	struct i2c_client *client;
};

static int airframe_probe(struct i2c_client *client)
{
	struct airframe *airframe;

	airframe = devm_kzalloc(&client->dev, sizeof(*airframe), GFP_KERNEL);
	if (!airframe)
		return -ENOMEM;
	airframe->client = client;
	i2c_set_clientdata(client, airframe);
	return 0;
}

static void airframe_remove(struct i2c_client *client)
{
	i2c_set_clientdata(client, NULL);
}

static const struct i2c_device_id airframe_id[] = {
	{ "airframe", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, airframe_id);

static struct i2c_driver airframe_driver = {
	.driver = {
		.name = "airframe",
	},
	.probe = airframe_probe,
	.remove = airframe_remove,
	.id_table = airframe_id,
};

module_i2c_driver(airframe_driver);

MODULE_AUTHOR("Drydock");
MODULE_DESCRIPTION("Airframe I2C peripheral");
MODULE_LICENSE("GPL");
