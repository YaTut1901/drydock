// SPDX-License-Identifier: GPL-2.0
/*
 * Airframe I2C device: four propeller speeds and a heading.
 *
 * Registers, big-endian int16:
 *   0x00 rpm0  0x02 rpm1  0x04 rpm2  0x06 rpm3
 *   0x08 heading, centidegrees
 */

#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/iio/iio.h>

struct airframe {
	struct i2c_client *client;
};

static int airframe_read_raw(struct iio_dev *indio_dev,
			     struct iio_chan_spec const *chan,
			     int *val, int *val2, long mask)
{
	struct airframe *af = iio_priv(indio_dev);
	u8 buf[2];
	int ret;

	if (mask != IIO_CHAN_INFO_RAW)
		return -EINVAL;

	ret = i2c_smbus_read_i2c_block_data(af->client, chan->address, 2, buf);
	if (ret < 0)
		return ret;
	*val = (s16)((buf[0] << 8) | buf[1]);
	return IIO_VAL_INT;
}

#define AIRFRAME_CHAN(_type, _idx, _addr, _name) {		\
	.type = _type,						\
	.indexed = 1,						\
	.channel = _idx,					\
	.address = _addr,					\
	.extend_name = _name,					\
	.info_mask_separate = BIT(IIO_CHAN_INFO_RAW),		\
}

static const struct iio_chan_spec airframe_channels[] = {
	AIRFRAME_CHAN(IIO_ANGL_VEL, 0, 0x00, "prop0"),
	AIRFRAME_CHAN(IIO_ANGL_VEL, 1, 0x02, "prop1"),
	AIRFRAME_CHAN(IIO_ANGL_VEL, 2, 0x04, "prop2"),
	AIRFRAME_CHAN(IIO_ANGL_VEL, 3, 0x06, "prop3"),
	AIRFRAME_CHAN(IIO_ANGL, 0, 0x08, "heading"),
};

static const struct iio_info airframe_info = {
	.read_raw = airframe_read_raw,
};

static int airframe_probe(struct i2c_client *client)
{
	struct iio_dev *indio_dev;
	struct airframe *af;

	indio_dev = devm_iio_device_alloc(&client->dev, sizeof(*af));
	if (!indio_dev)
		return -ENOMEM;

	af = iio_priv(indio_dev);
	af->client = client;
	indio_dev->name = "airframe0";
	indio_dev->info = &airframe_info;
	indio_dev->modes = INDIO_DIRECT_MODE;
	indio_dev->channels = airframe_channels;
	indio_dev->num_channels = ARRAY_SIZE(airframe_channels);
	return devm_iio_device_register(&client->dev, indio_dev);
}

static const struct i2c_device_id airframe_id[] = {
	{ "airframe", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, airframe_id);

static const struct of_device_id airframe_of_match[] = {
	{ .compatible = "drydock,airframe" },
	{ }
};
MODULE_DEVICE_TABLE(of, airframe_of_match);

static struct i2c_driver airframe_driver = {
	.driver = {
		.name = "airframe",
		.of_match_table = airframe_of_match,
	},
	.probe = airframe_probe,
	.id_table = airframe_id,
};
module_i2c_driver(airframe_driver);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("drydock airframe I2C device");
